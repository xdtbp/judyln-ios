#!/usr/bin/env python3
"""One render pass per Metal pass, not per draw.

Measured on 2026-11-06 08:00 boot (plugin built 23:40:39):

  * 20 frames in 40 s, deltas quantised to 500 ms multiples (0.499 / 1.005 /
    2.010 / 3.015 ...), while the GPU did 167 ms of work in the whole session.
  * `mi8gpu: cost` grew by 64 submissions / 91 flushes for those 40 s.

The CPU was not doing anything expensive enough to explain that; the driver was
ending a render pass after every draw and starting another.  Two lines did it:

    pipe->set_framebuffer_state(pipe, &fb);              (start of each draw)
    pipe->set_framebuffer_state(pipe, &(struct ...){0});  (end of each draw)

and a pipe_surface made and destroyed per draw.  Gallium keys a batch on the
framebuffer state and compares surfaces by pointer, so a new surface each draw
is a new framebuffer each draw: freedreno flushes, stores the tiles, and starts
a new pass for the next one.  Every draw but the last lands in a pass whose
load action does not bring the previous contents back, which is why the picture
is the clear colour plus the last draw's shape -- blocks of solid colour.

So: one render surface per texture, kept until the texture dies, and the
framebuffer left bound between draws.  Same attachments compare equal, the
state call is a no-op, and a pass lands in one batch.
"""
import io
import os
import sys

AIR = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\tools\mesa\air\air_metal.c"
USER = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m"


def read(path):
    with io.open(path, "r", encoding="utf-8", newline="") as f:
        return f.read()


def write(path, text):
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def sub(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit("%s: anchor found %d times, expected 1" % (what, n))
    print("  %-36s ok" % what)
    return text.replace(old, new, 1)


# ---------------------------------------------------------------- air_metal.c
s = read(AIR)
print("air_metal.c: %d bytes" % len(s))

s = sub(s, """   struct pipe_sampler_view *view;  /* made when a dispatch first samples it, then kept */
""", """   struct pipe_sampler_view *view;  /* made when a dispatch first samples it, then kept */
   /* The render surface this texture is drawn into, made on first use and kept until the
    * texture dies.  See texture_render_surface: a surface made per draw is a framebuffer
    * per draw, which is a render pass per draw.
    */
   struct pipe_surface *rt_surface;
   enum pipe_format rt_surface_format;
""", "struct rwa_texture fields")

s = sub(s, """   /* Whether this is the rasterizer in plain C rather than the Adreno. Kept because one
""", """   /* The surfaces of the framebuffer the context was last given, so that destroying a
    * texture whose surface is still bound can take the binding away first.  rwa_render_draw
    * deliberately leaves the framebuffer bound between draws (that is what keeps a pass in
    * one batch), so the unbind cannot happen there any more.
    */
   struct pipe_surface *bound_cbufs[PIPE_MAX_COLOR_BUFS];
   unsigned bound_nr_cbufs;
   struct pipe_surface *bound_zsbuf;

   /* Whether this is the rasterizer in plain C rather than the Adreno. Kept because one
""", "struct rwa_device fields")

s = sub(s, """void
rwa_texture_destroy(struct rwa_texture *texture)
{
   if (!texture)
      return;
   argbuf_scrub(texture->device, NULL, texture, NULL);
""", """/*
 * The render surface of a texture, made once.
 *
 * THIS IS THE FIX FOR TWO SYMPTOMS, and neither of them looks like a surface lifetime
 * problem from the outside.  A draw that made its own surface got a new pointer every
 * time; Gallium keys its batch on the framebuffer state, which compares surfaces by
 * pointer, so every draw was a different framebuffer.  freedreno therefore ended the
 * render pass after each one: tiles stored (11 MB a draw, and the 1-2 s a frame measured
 * on the phone), and the pass after it did not load what the previous one had left, so
 * every draw but the last was thrown away -- a picture of the clear colour plus one
 * draw's shape, which is what "blocks of solid colour everywhere" was.
 *
 * One surface per texture, and the framebuffer left bound in rwa_render_draw, makes the
 * state call a no-op for the next draw of the same pass: one pass, one tile store.
 */
static struct pipe_surface *
texture_render_surface(struct rwa_texture *texture, char *why, size_t why_size)
{
   struct pipe_context *pipe = texture->device->pipe;
   enum pipe_format format = texture->res->format;

   if (texture->rt_surface) {
      if (texture->rt_surface_format == format)
         return texture->rt_surface;
      /* A surface is a view of the resource in one format, so a second format is a
       * second view and the old one has to go first.
       */
      pipe->surface_destroy(pipe, texture->rt_surface);
      texture->rt_surface = NULL;
   }
   texture->rt_surface = pipe->create_surface(pipe, texture->res,
      &(struct pipe_surface){ .format = format });
   if (!texture->rt_surface) {
      say(why, why_size, "%s would not make a render surface of a %s texture",
          rwa_device_name(texture->device), texture->format_name);
      return NULL;
   }
   texture->rt_surface_format = format;
   return texture->rt_surface;
}

/* Take the framebuffer away if it still names this texture's surface, before the surface
 * goes.  A context left holding a freed surface is the trap rwa_sampler_destroy is about,
 * and now that a draw does not unbind, this is the only place that can happen.
 */
static void
texture_unbind_if_current(struct rwa_texture *texture)
{
   struct rwa_device *device = texture->device;
   bool bound = false;

   if (!texture->rt_surface)
      return;
   for (unsigned i = 0; i < device->bound_nr_cbufs; i++)
      if (device->bound_cbufs[i] == texture->rt_surface)
         bound = true;
   if (device->bound_zsbuf == texture->rt_surface)
      bound = true;
   if (!bound)
      return;
   device->pipe->set_framebuffer_state(device->pipe,
                                       &(struct pipe_framebuffer_state){ 0 });
   device->bound_nr_cbufs = 0;
   device->bound_zsbuf = NULL;
}

void
rwa_texture_destroy(struct rwa_texture *texture)
{
   if (!texture)
      return;
   argbuf_scrub(texture->device, NULL, texture, NULL);
   /* The framebuffer first, then the surface it names: see texture_unbind_if_current. */
   texture_unbind_if_current(texture);
   if (texture->rt_surface)
      texture->device->pipe->surface_destroy(texture->device->pipe, texture->rt_surface);
""", "texture_render_surface + destroy")

s = sub(s, """   for (unsigned i = 0; i < draw->color_count; i++) {
      surf[i] = pipe->create_surface(pipe, draw->color[i]->res,
         &(struct pipe_surface){ .format = draw->color[i]->res->format });
      if (!surf[i]) {
         say(why, why_size, "%s would not make a render surface of colour attachment %u",
             rwa_device_name(device), i);
         for (unsigned j = 0; j < i; j++)
            pipe->surface_destroy(pipe, surf[j]);
         return -1;
      }
      fb.cbufs[i] = surf[i];
   }
   if (draw->depth) {
      zsurf = pipe->create_surface(pipe, draw->depth->res,
         &(struct pipe_surface){ .format = draw->depth->res->format });
      if (!zsurf) {
         say(why, why_size, "%s would not make a render surface of the depth attachment",
             rwa_device_name(device));
         for (unsigned j = 0; j < draw->color_count; j++)
            pipe->surface_destroy(pipe, surf[j]);
         return -1;
      }
      fb.zsbuf = zsurf;
   }
   pipe->set_framebuffer_state(pipe, &fb);
""", """   for (unsigned i = 0; i < draw->color_count; i++) {
      /* The texture's own surface, not a new one: see texture_render_surface.  A failure
       * here leaves the surfaces already handed out alone -- they belong to the textures
       * and outlive this draw.
       */
      surf[i] = texture_render_surface(draw->color[i], why, why_size);
      if (!surf[i])
         return -1;
      fb.cbufs[i] = surf[i];
   }
   if (draw->depth) {
      zsurf = texture_render_surface(draw->depth, why, why_size);
      if (!zsurf)
         return -1;
      fb.zsbuf = zsurf;
   }
   pipe->set_framebuffer_state(pipe, &fb);
   /* Remembered so that rwa_texture_destroy can take the binding away before the surface
    * goes (texture_unbind_if_current).
    */
   device->bound_nr_cbufs = draw->color_count;
   for (unsigned i = 0; i < draw->color_count; i++)
      device->bound_cbufs[i] = surf[i];
   for (unsigned i = draw->color_count; i < PIPE_MAX_COLOR_BUFS; i++)
      device->bound_cbufs[i] = NULL;
   device->bound_zsbuf = zsurf;
""", "cached surfaces at draw start")

s = sub(s, """   /* The framebuffer is released before the surfaces are destroyed, and both before the
    * caller's next call, which may be rwa_texture_destroy on one of these attachments:
    * a context still holding a surface of a freed resource is the same trap as a bound
    * sampler state (rwa_sampler_destroy).
    */
   pipe->set_framebuffer_state(pipe, &(struct pipe_framebuffer_state){ 0 });
   /* Do NOT destroy here: the GPU is still running this draw. rwa_finish()
    * destroys them once the frame fence has completed. */
   for (unsigned i = 0; i < draw->color_count; i++)
      if (surf[i])
         rwa_surface_defer(pipe, surf[i]);
   if (zsurf)
      rwa_surface_defer(pipe, zsurf);
   return rc;
""", """   /* THE FRAMEBUFFER IS LEFT BOUND, on purpose, and the surfaces are not destroyed.
    *
    * Unbinding here is what used to end the batch after every single draw, and a draw is
    * not a pass: the next draw of this pass is overwhelmingly likely to name the same
    * attachments, and set_framebuffer_state with the same surfaces is a no-op in both
    * drivers.  So the pass stays in one batch and is stored once, which is both the tile
    * traffic and the correctness problem in one fix (texture_render_surface has the
    * measurement).  The surfaces belong to their textures now, so nothing here may free
    * them; the binding is taken away in rwa_texture_destroy when a texture dies.
    */
   (void)surf;
   (void)zsurf;
   return rc;
""", "leave framebuffer bound")

s = sub(s, """/* ---------------------------------------------------------------------------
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

""", """/* ---------------------------------------------------------------------------
 * Render surfaces now live as long as their textures (texture_render_surface), which is
 * what the deferred queue here was standing in for.  The queue is gone with it: there is
 * nothing left that a draw creates and has to hand on for later.
 */
""", "drop deferred surface queue")

s = sub(s, """   int rc = finish_or_say_why(device, false, "work", why, why_size);

   /* The frame fence has come back: only now may the surfaces the draws used go. */
   rwa_surfaces_release();
   return rc;
""", """   int rc = finish_or_say_why(device, false, "work", why, why_size);

   /* The frame fence has come back.  Nothing is released here: the render surfaces belong
    * to their textures and go with them (rwa_texture_destroy).
    */
   return rc;
""", "rwa_finish")

write(AIR, s)
print("air_metal.c: %d bytes after" % len(s))

# ------------------------------------------------------------- redwoodmetal.m
u = read(USER)
print("redwoodmetal.m: %d bytes" % len(u))

u = sub(u, """#include <sys/sysctl.h>
""", """#include <sys/sysctl.h>
#include <time.h>
""", "include time.h")

u = sub(u, """/* Limited diagnostic output: a boot log drops lines when too many come at once. */
static unsigned gVariantPipelinePrints;
""", """/* Milliseconds off a clock that does not jump, for the frame timing below. */
static double
rw_now_ms(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0.0;
	return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1000000.0;
}

/* Limited diagnostic output: a boot log drops lines when too many come at once. */
static unsigned gVariantPipelinePrints;
""", "rw_now_ms")

u = sub(u, """	_status = RW_CB_COMMITTED;
	for (RedwoodMetalWork *work in _work) {
""", """	_status = RW_CB_COMMITTED;
	/* Where the time of a frame goes. The 2026-11-06 08:00 boot spent 20 frames in 40 s
	 * with 167 ms of GPU work in the whole session, so the answer is in one of these three
	 * numbers rather than in the GPU. Printed for the first frames and then rarely, because
	 * a boot log drops lines when too many come at once. */
	double tStart = rw_now_ms(), tReplay = 0.0, tWait = 0.0;
	for (RedwoodMetalWork *work in _work) {
""", "commit timing start")

u = sub(u, """	_status = RW_CB_SCHEDULED;   /* submitted; the fence below is what makes it completed */
	if (metal_scan_enabled()) {
""", """	tReplay = rw_now_ms();
	_status = RW_CB_SCHEDULED;   /* submitted; the fence below is what makes it completed */
	if (metal_scan_enabled()) {
""", "commit timing replay")

u = sub(u, """		[self waitUntilCompleted];   /* no display hand-off is allowed before the GPU finished */
		metal_scan_register((id)[_queue device]);
	}
done:
""", """		[self waitUntilCompleted];   /* no display hand-off is allowed before the GPU finished */
		double tWaited = rw_now_ms();
		metal_scan_register((id)[_queue device]);
		double tHanded = rw_now_ms();
		if (gMetalCommits < 24 || (gMetalCommits % 40) == 0) {
			rw_print("frame %u timing: replay %.1f ms, gpu wait %.1f ms, handoff %.1f ms\\n",
			    gMetalCommits, tReplay - tStart, tWaited - tReplay, tHanded - tWaited);
		}
		tWait = tWaited;
	}
done:
	(void)tWait;
""", "commit timing print")

u = sub(u, """	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {
""", """	double tRead = rw_now_ms(), tMid, tWrote;
	if (mesa.texture_read([(RedwoodMetalTexture *)src mesaTexture], 0, 0, origin, size,
			      scratch, row, why, sizeof(why)) != 0) {
""", "scan timing read")

u = sub(u, """	if (mesa.texture_write([(RedwoodMetalTexture *)dst mesaTexture], 0, 0, origin, size,
			       scratch, row, why, sizeof(why)) != 0) {
""", """	tMid = rw_now_ms();
	if (mesa.texture_write([(RedwoodMetalTexture *)dst mesaTexture], 0, 0, origin, size,
			       scratch, row, why, sizeof(why)) != 0) {
""", "scan timing mid")

u = sub(u, """	gMetalScanBlits++;
""", """	gMetalScanBlits++;
	tWrote = rw_now_ms();
	if (gMetalScanBlits < 24 || (gMetalScanBlits % 40) == 0) {
		printf("metal scan: frame %u timing: read %.1f ms, write %.1f ms\\n",
		       (unsigned)gMetalScanBlits, tMid - tRead, tWrote - tMid);
	}
""", "scan timing print")

write(USER, u)
print("redwoodmetal.m: %d bytes after" % len(u))
print("\nall patches applied")
