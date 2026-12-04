#!/usr/bin/env python3
"""Deep profiling build: where a frame's 2.2 s of CPU actually goes, and what the
frame looks like.

Evidence from the 2026-11-06 10:40 boot (payload c57d583e):

  * `mi8gpu: cost: 128 submissions: 67288 us in the ring code, 166019 us
    flushing 503424 KB in 176 calls` -- the GPU encoded 67 ms of commands for
    the WHOLE boot.  The GPU is idle; none of this is its fault.
  * `frame N timing: replay 2210.5 ms, gpu wait 18.4 ms, handoff 30.1 ms` --
    the 2.2 s is CPU time inside -commit's work loop.
  * `metal scan: frame 1 census ... 2 distinct in first 8192 px: 0000ffff
    0000ff00`, exactly 1370250 of 2740500 differing (half).  Two flat colours.

So: split rwa_render_draw into its phases and time each, name the fragment
shader of every draw, and print the frame as a character thumbnail so the shape
of the colour blocks is visible in the log.

Everything below is additive: no behaviour changes, so the timings are of the
same code that produced the numbers above.
"""
import io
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
    if text.count(old) != 1:
        sys.exit("%s: %d matches, wanted exactly 1\n--- anchor ---\n%r"
                 % (what, text.count(old), old[:200]))
    return text.replace(old, new)


# ---------------------------------------------------------------- air_metal.c
air = read(AIR)

HEAD = '#include "air_metal.h"'

PROF_BLOCK = r'''/*
 * ---------------------------------------------------------------------------
 * PROF, 2026-11-06.  Where a frame's CPU time goes, and what each draw is.
 *
 * Added because the 10:40 boot spent 2.2 s of CPU per frame while the GPU
 * encoded 67 ms of commands for the whole session: the cost is on this side,
 * and "this side" is a few places -- surface lookup, the framebuffer change,
 * the state binds, and draw_vbo (which is where ir3 compiles and links a
 * variant it has not seen).  Timed apart so one boot names the expensive one
 * instead of the next guess.  Additive only.
 */
#include <time.h>

static double
prof_ms(void)
{
   struct timespec ts;
   clock_gettime(CLOCK_MONOTONIC, &ts);
   return (double)ts.tv_sec * 1000.0 + (double)ts.tv_nsec / 1000000.0;
}

static struct {
   unsigned frame;
   unsigned draws;
   unsigned fb_new, fb_same;
   double t_surface, t_fb;
   double t_bind, t_draw, t_total;
   double t_draw_first, t_draw_again;
   unsigned n_first, n_again;
   double t_flush;
   unsigned slow_i;
   double slow_ms;
} g_prof;

static const struct rwa_render *g_prof_last_render;

static void
prof_report(void)
{
   printf("PROF frame %u: %u draws (new render %u @ %.1f ms, repeat %u @ %.1f ms), "
          "surface %.1f + fb %.1f, bind %.1f, draw %.1f, total %.1f, "
          "flush+wait %.1f ms; fb new %u same %u; slowest draw %u %.1f ms\n",
          g_prof.frame, g_prof.draws,
          g_prof.n_first, g_prof.n_first ? g_prof.t_draw_first / g_prof.n_first : 0.0,
          g_prof.n_again, g_prof.n_again ? g_prof.t_draw_again / g_prof.n_again : 0.0,
          g_prof.t_surface, g_prof.t_fb, g_prof.t_bind, g_prof.t_draw,
          g_prof.t_total, g_prof.t_flush, g_prof.fb_new, g_prof.fb_same,
          g_prof.slow_i, g_prof.slow_ms);
}

'''

air = sub(air, HEAD, HEAD + "\n\n" + PROF_BLOCK, "air: prof block after the contract's header")

air = sub(air, "   struct pipe_surface *surf[PIPE_MAX_COLOR_BUFS] = { 0 };",
          "   double __p0 = prof_ms(), __p1 = __p0, __p2 = __p0, __p3 = __p0, __p4 = __p0;\n"
          "   struct pipe_surface *__old0 = device->bound_cbufs[0];\n"
          "   const unsigned __oldn = device->bound_nr_cbufs;\n"
          "   struct pipe_surface *surf[PIPE_MAX_COLOR_BUFS] = { 0 };",
          "air: entry marks")

air = sub(air, "   pipe->set_framebuffer_state(pipe, &fb);",
          "   __p1 = prof_ms();\n   pipe->set_framebuffer_state(pipe, &fb);",
          "air: mark before set_framebuffer_state")

air = sub(air, "   device->bound_zsbuf = zsurf;",
          "   device->bound_zsbuf = zsurf;\n   __p2 = prof_ms();",
          "air: mark after framebuffer binding")

DRAW_TAIL = (
    "      __p3 = prof_ms();\n"
    "      pipe->draw_vbo(pipe, &info, 0, NULL, &sc, 1);\n"
    "      __p4 = prof_ms();\n"
    "      {\n"
    "         const bool __sametarget = (__oldn == draw->color_count) &&\n"
    "                                   (draw->color_count == 0 || __old0 == surf[0]);\n"
    "         const bool __first = (g_prof_last_render != render);\n"
    "         const double __d = __p4 - __p3;\n"
    "\n"
    "         g_prof.draws++;\n"
    "         g_prof.t_surface += __p1 - __p0;\n"
    "         g_prof.t_fb += __p2 - __p1;\n"
    "         g_prof.t_bind += __p3 - __p2;\n"
    "         g_prof.t_draw += __d;\n"
    "         g_prof.t_total += __p4 - __p0;\n"
    "         if (__first) { g_prof.n_first++; g_prof.t_draw_first += __d; }\n"
    "         else         { g_prof.n_again++; g_prof.t_draw_again += __d; }\n"
    "         g_prof_last_render = render;\n"
    "         if (__sametarget) g_prof.fb_same++; else g_prof.fb_new++;\n"
    "         if (__d >= g_prof.slow_ms) { g_prof.slow_ms = __d; g_prof.slow_i = g_prof.draws; }\n"
    "\n"
    "         if (g_prof.frame < 6 && g_prof.draws <= 12) {\n"
    "            printf(\"PROF draw %u.%u: %s prim %u count %u%s inst %u -> %ux%u \"\n"
    "                   \"cbufs %u depth %d, surface %.2f fb %.2f bind %.2f \"\n"
    "                   \"draw %.2f ms, target %s\\n\",\n"
    "                   g_prof.frame, g_prof.draws, fname, draw->primitive,\n"
    "                   draw->vertex_count, draw->index_buffer ? \"i\" : \"\",\n"
    "                   draw->instance_count ? draw->instance_count : 1u, w, h,\n"
    "                   draw->color_count, draw->depth != NULL,\n"
    "                   __p1 - __p0, __p2 - __p1, __p3 - __p2, __d,\n"
    "                   __sametarget ? \"same\" : \"NEW\");\n"
    "         }\n"
    "      }"
)
air = sub(air, "      pipe->draw_vbo(pipe, &info, 0, NULL, &sc, 1);",
          DRAW_TAIL, "air: mark around draw_vbo")

air = sub(air, '   int rc = finish_or_say_why(device, false, "work", why, why_size);',
          '   double __f0 = prof_ms();\n'
          '   int rc = finish_or_say_why(device, false, "work", why, why_size);\n'
          '   g_prof.t_flush = prof_ms() - __f0;\n'
          '   if (g_prof.draws != 0) {\n'
          '      prof_report();\n'
          '      memset(&g_prof, 0, sizeof(g_prof));\n'
          '      g_prof.frame++;\n'
          '   }',
          "air: report at rwa_finish")

# -------------------------------------------------------------- redwoodmetal.m
user = read(USER)

PIPE_BODY = ("\t_owner = device;\n\t_render = render;\n\t_info = *info;\n"
             "\tif (info->generated_vertex_stage) {")
user = sub(user, PIPE_BODY,
           "\t{\n"
           "\t\tstatic unsigned __pn;\n"
           "\t\tif (__pn < 40) {\n"
           "\t\t\tconst char *__l = [[descriptor label] UTF8String];\n"
           "\t\t\tprintf(\"PROF pipe %u: render %p label %s\\n\",\n"
           "\t\t\t       __pn, (void *)render, __l ? __l : \"(none)\");\n"
           "\t\t\t__pn++;\n"
           "\t\t}\n"
           "\t}\n" + PIPE_BODY,
           "user: pipeline label print")

user = sub(user, "struct rwa_texture *color[8] = { NULL };",
           "double __prep0 = rw_now_ms();\nstruct rwa_texture *color[8] = { NULL };",
           "user: runDraw entry mark")

user = sub(user, "\tif (mesa.render_draw([work->render render], &draw, why, size) != 0) {",
           "\tdouble __prep1 = rw_now_ms();\n"
           "\tgPrepMS += __prep1 - __prep0;\n"
           "\tif (mesa.render_draw([work->render render], &draw, why, size) != 0) {",
           "user: runDraw mark before render_draw")

user = sub(user, "\t}\n\treturn YES;\n}\n\n- (void)failWith:(const char *)reason",
           "\t}\n"
           "\tgRenderMS += rw_now_ms() - __prep1;\n"
           "\treturn YES;\n}\n\n- (void)failWith:(const char *)reason",
           "user: runDraw mark after render_draw")

user = sub(user, "static int gMetalScanFrames;",
           "static double gPrepMS;      /* PROF: everything in runDraw before render_draw */\n"
           "static double gRenderMS;    /* PROF: mesa.render_draw itself */\n"
           "static int gMetalScanFrames;",
           "user: prof globals")

FRAME_LINE = ('\t\t\trw_print("frame %u timing: replay %.1f ms, gpu wait %.1f ms, handoff %.1f ms\\n",\n'
              '\t\t\t    gMetalCommits, tReplay - tStart, tWaited - tReplay, tHanded - tWaited);')
user = sub(user, FRAME_LINE,
           '\t\t\trw_print("frame %u timing: replay %.1f ms (prep %.1f, render_draw %.1f), '
           'gpu wait %.1f ms, handoff %.1f ms\\n",\n'
           '\t\t\t    gMetalCommits, tReplay - tStart, gPrepMS, gRenderMS,\n'
           '\t\t\t    tWaited - tReplay, tHanded - tWaited);',
           "user: frame line with the split")

user = sub(user, "\t\ttWait = tWaited;",
           "\t\ttWait = tWaited;\n\t\tgPrepMS = 0.0;\n\t\tgRenderMS = 0.0;",
           "user: reset the split counters")

THUMB = r'''		/* PROF: the frame as characters, so a log says what the blocks
		 * look like instead of only how many distinct values they hold.
		 * One char per block, sixteen values at most, legend below. */
		if (gMetalScanBlits <= 3 || (gMetalScanBlits % 60) == 0) {
			uint32_t pal[16];
			unsigned paln = 0;
			char line[25];
			unsigned tx, ty, k;

			printf("metal scan: frame %u thumbnail, one char per %ux%u block\n",
			       (unsigned)gMetalScanBlits, gMetalScanWidth / 24,
			       gMetalScanHeight / 48);
			for (ty = 0; ty < 48; ty++) {
				for (tx = 0; tx < 24; tx++) {
					size_t x = (size_t)gMetalScanWidth * (2 * tx + 1) / 48;
					size_t y = (size_t)gMetalScanHeight * (2 * ty + 1) / 96;
					const uint32_t *r = (const uint32_t *)((char *)scratch + row * y);
					uint32_t v = r[x];

					for (k = 0; k < paln; k++)
						if (pal[k] == v) break;
					if (k == paln) {
						if (paln < 16) pal[paln++] = v;
						else { line[tx] = '?'; continue; }
					}
					line[tx] = "0123456789abcdef"[k];
				}
				line[24] = 0;
				printf("metal scan: |%s|\n", line);
			}
			for (k = 0; k < paln; k++)
				printf("metal scan:   %c = %08x\n",
				       "0123456789abcdef"[k], pal[k]);
		}
		/* And what actually landed in the scan surface the DPU reads. */'''

user = sub(user, "/* And what actually landed in the scan surface the DPU reads. */",
           THUMB, "user: thumbnail")

write(AIR, air)
print("air_metal.c   patched")
write(USER, user)
print("redwoodmetal.m patched")
