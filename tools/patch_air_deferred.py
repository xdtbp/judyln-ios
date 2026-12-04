# -*- coding: utf-8 -*-
"""
Round 27: fix the use-after-free introduced by the perf fix, WITHOUT losing it.

What the 23:41 build proved (boot log usb-20261105-235554):
  * the perf fix WORKED: "64 submissions: 36343 us in the ring code,
    4 us flushing 0 KB in 64 calls" -- from 2,039,445 us / 4298 calls to 4 us.
  * but backboardd crashed 20 times (18x signal 11, 1x signal 6):
      "malloc: Incorrect checksum for freed object ... Corrupt value:
       0x80000000ffffffff"  <- GPU writing into freed heap.
    Cause: rwa_render_draw destroys its pipe_surface at the end of EVERY draw.
    With the per-draw flush+fence removed, those destroys happen while the GPU
    is still executing the commands that reference the surfaces.

The minimal correct fix is NOT to restore the per-draw wait (that brings back
2 s/frame). It is to keep GPU work asynchronous across the frame and defer
surface destruction until the frame fence has completed -- i.e. rwa_finish(),
which -waitUntilCompleted calls once at hand-off.

Changes (air_metal.c only):
  1. a growable list of surfaces pending destruction;
  2. rwa_render_draw defers its cbuf/zsbuf surfaces instead of destroying them;
  3. rwa_finish() flushes + waits for the fence FIRST, then destroys them.

Error paths that destroy freshly created surfaces (before any GPU command
referenced them) stay as they are. compute dispatch still waits on its own.
"""
import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\tools\mesa\air\air_metal.c"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


DEFERRED = r"""
/* ---------------------------------------------------------------------------
 * Frame-lifetime render surfaces.
 *
 * rwa_render_draw used to destroy its pipe_surface at the end of every draw.
 * That is only safe while every draw also flushes and waits for the GPU fence.
 * With the per-draw wait removed (the 2 s/frame fix), the destroys ran while
 * the GPU was still executing commands referencing those surfaces, which
 * corrupted the heap ("Incorrect checksum for freed object", signal 11/6).
 *
 * Surfaces are therefore collected here and destroyed in rwa_finish(), AFTER
 * the frame fence has completed. One frame = many draws = one flush/wait.
 */
static struct pipe_surface **rwa_pending_surfaces;
static unsigned rwa_pending_count, rwa_pending_cap;
static struct pipe_context *rwa_pending_pipe;

static void
rwa_surface_defer(struct pipe_context *pipe, struct pipe_surface *surface)
{
   if (!surface)
      return;
   if (rwa_pending_count == rwa_pending_cap) {
      unsigned cap = rwa_pending_cap ? rwa_pending_cap * 2 : 64;
      struct pipe_surface **grown = realloc(rwa_pending_surfaces,
                                            (size_t)cap * sizeof(*grown));
      if (!grown) {           /* out of memory: the GPU may still use it, but
                               * leaking one surface beats corrupting the heap */
         return;
      }
      rwa_pending_surfaces = grown;
      rwa_pending_cap = cap;
   }
   rwa_pending_pipe = pipe;
   rwa_pending_surfaces[rwa_pending_count++] = surface;
}

static void
rwa_surfaces_release(void)
{
   for (unsigned i = 0; i < rwa_pending_count; i++)
      if (rwa_pending_surfaces[i])
         rwa_pending_pipe->surface_destroy(rwa_pending_pipe,
                                           rwa_pending_surfaces[i]);
   rwa_pending_count = 0;
}

static int
finish_or_say_why(struct rwa_device *device, bool required, const char *what,
                  char *why, size_t why_size)"""


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-deferred")
    print("backup: air_metal.c.before-deferred")

    old1 = """static int
finish_or_say_why(struct rwa_device *device, bool required, const char *what,
                  char *why, size_t why_size)"""
    s = sub(s, old1, DEFERRED.lstrip("\n"), "add deferred-surface list")

    old2 = """int
rwa_finish(struct rwa_device *device, char *why, size_t why_size)
{
   return finish_or_say_why(device, false, "work", why, why_size);
}"""
    new2 = """int
rwa_finish(struct rwa_device *device, char *why, size_t why_size)
{
   int rc = finish_or_say_why(device, false, "work", why, why_size);

   /* The frame fence has come back: only now may the surfaces the draws used go. */
   rwa_surfaces_release();
   return rc;
}"""
    s = sub(s, old2, new2, "release surfaces after the frame fence")

    old3 = """   pipe->set_framebuffer_state(pipe, &(struct pipe_framebuffer_state){ 0 });
   for (unsigned i = 0; i < draw->color_count; i++)
      if (surf[i])
         pipe->surface_destroy(pipe, surf[i]);
   if (zsurf)
      pipe->surface_destroy(pipe, zsurf);
   return rc;
}"""
    new3 = """   pipe->set_framebuffer_state(pipe, &(struct pipe_framebuffer_state){ 0 });
   /* Do NOT destroy here: the GPU is still running this draw. rwa_finish()
    * destroys them once the frame fence has completed. */
   for (unsigned i = 0; i < draw->color_count; i++)
      if (surf[i])
         rwa_surface_defer(pipe, surf[i]);
   if (zsurf)
      rwa_surface_defer(pipe, zsurf);
   return rc;
}"""
    s = sub(s, old3, new3, "defer surface destruction in rwa_render_draw")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
