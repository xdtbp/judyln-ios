#!/usr/bin/env python3
"""Fix the per-draw multi-megabyte constant-buffer upload, and prove it.

What the previous boot (009e0473) measured, per draw:

    vp 0.01 state 0.01 shader 0.01 vbuf 0.01 texF 29.20 texV 16.33 clear 0.00

so 100% of the 273 ms frame is in bind_stage(), the two stage binders.  Inside
bind_stage the only call that does work proportional to a *size* is
set_constant_buffer on the user_buffer path: freedreno's fd_set_constant_buffer
calls u_upload_data(..., cb->buffer_size, ...) which memcpy's the whole thing
on every single bind.  air_metal.c computed

    size_t want = r->size && r->size <= left ? r->size : left;

and r->size is `air.buffer_size when given, else 0`.  A shader with no such
metadata therefore uploads *everything left in the buffer* -- CA's uniform
buffers are megabytes -- on every draw, in both stages.  That is the 16/19/29 ms
quanta, it is why the cost is per-draw and size-independent of the render
target, and why the same draw position costs the same every frame.

The fix caps the fallback at 64 KiB (generous for a Metal constant block;
set*Bytes: is capped at 4 KiB, anything bigger comes from an aligned MTLBuffer
and takes the other path).  A diagnostic print shows the actual numbers.

Also in this build, because guessing has been expensive:
  * bind_stage is timed by call site (loop / view creation / set_constant_buffer
    / set_shader_buffers / set_sampler_views / set_shader_images /
    bind_sampler_states), with a per-frame summary `PROF stage:`.  If the clamp
    is not the whole story this line names the remaining one.
  * `PROF geom` had a bug: the base pointer already includes
    index_buffer_offset, and the probe added index_start *again*, so it printed
    vertex/half-float data instead of indices.  Fixed, and it now prints the
    offset and the first eight floats of vertex stream 0 -- enough to see
    whether one corner of the quad is bad (the half-screen triangle).

Anchored and asserted.  Refuses to run twice.
"""
import io
import sys

SRC = (r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios'
       r'\tools\mesa\air\air_metal.c')

MARK = 'A shader with no air.buffer_size'


def sub(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit('%s: anchor matched %d times, wanted 1\n  %r' % (what, n, old[:140]))
    return text.replace(old, new, 1)


def main():
    t = io.open(SRC, encoding='utf-8', newline='').read()
    if MARK in t:
        sys.exit('already applied')

    # ---- counters ---------------------------------------------------------
    t = sub(t, '   double t_vp, t_state, t_shader, t_vbuf, t_texf, t_texv, t_clear;\n',
            '   double t_vp, t_state, t_shader, t_vbuf, t_texf, t_texv, t_clear;\n'
            '   double t_loop, t_viewmk, t_cb, t_ssbo, t_views, t_images, t_samplers;\n'
            '   unsigned n_cb, n_cb_user;\n'
            '   size_t cb_bytes;\n',
            'prof struct')

    # ---- frame report -----------------------------------------------------
    t = sub(t, '          g_prof.t_texf, g_prof.t_texv, g_prof.t_clear);\n}\n',
            '          g_prof.t_texf, g_prof.t_texv, g_prof.t_clear);\n'
            '   printf("PROF stage: loop %.1f (viewmk %.1f) cbuf %.1f (%u calls, "\n'
            '          "%u user, %zu KB) ssbo %.1f views %.1f images %.1f "\n'
            '          "samplers %.1f ms\\n",\n'
            '          g_prof.t_loop, g_prof.t_viewmk, g_prof.t_cb, g_prof.n_cb,\n'
            '          g_prof.n_cb_user, g_prof.cb_bytes / 1024,\n'
            '          g_prof.t_ssbo, g_prof.t_views, g_prof.t_images,\n'
            '          g_prof.t_samplers);\n}\n',
            'prof report')

    # ---- bind_stage entry locals -----------------------------------------
    t = sub(t, '           size_t why_size)\n{\n'
               '   struct pipe_context *pipe = device->pipe;\n\n'
               '   /* Each buffer bound as whatever the shader declared the index to be.',
            '           size_t why_size)\n{\n'
            '   struct pipe_context *pipe = device->pipe;\n'
            '   double __s0 = prof_ms(), __sLoop, __cbLocal = 0.0, __t0;\n'
            '   unsigned __ncb = 0, __nuser = 0;\n'
            '   size_t __cbbytes = 0;\n\n'
            '   /* Each buffer bound as whatever the shader declared the index to be.',
            'bind_stage locals')

    # ---- time the sampler-view creation ----------------------------------
    t = sub(t, '            t->view = pipe->create_sampler_view(pipe, t->res, &tmpl);',
            '            __t0 = prof_ms();\n'
            '            t->view = pipe->create_sampler_view(pipe, t->res, &tmpl);\n'
            '            g_prof.t_viewmk += prof_ms() - __t0;',
            'view creation')

    # ---- THE FIX + the numbers -------------------------------------------
    t = sub(t, '            size_t want = r->size && r->size <= left ? r->size : left;\n',
            '            /* A shader with no air.buffer_size used to upload everything left\n'
            '             * in the buffer here. freedreno copies cb->buffer_size bytes on\n'
            '             * every set_constant_buffer (u_upload_data), so a multi-megabyte\n'
            '             * uniform buffer cost 16-30 ms per draw, per stage. 64 KiB is\n'
            '             * generous for a constant block and bounded; Metal\'s set*Bytes:\n'
            '             * is capped at 4 KiB, anything larger is an aligned MTLBuffer.\n'
            '             */\n'
            '            size_t want = r->size && r->size <= left\n'
            '                            ? r->size : MIN2(left, (size_t)65536);\n'
            '            if (g_prof.frame < 3 && __nuser < 20)\n'
            '               printf("PROF cbuf: %s stage %d idx %u air_size %u "\n'
            '                      "buf %zu off %zu left %zu want %zu\\n",\n'
            '                      name, (int)stage, r->index, r->size, b->size,\n'
            '                      boffset, left, want);\n',
            'the fix')

    # ---- time set_constant_buffer ----------------------------------------
    t = sub(t, '         pipe->set_constant_buffer(pipe, stage, r->index, false, &cb);',
            '         __t0 = prof_ms();\n'
            '         pipe->set_constant_buffer(pipe, stage, r->index, false, &cb);\n'
            '         __cbLocal += prof_ms() - __t0;\n'
            '         __ncb++;\n'
            '         if (cb.user_buffer) {\n'
            '            __nuser++;\n'
            '            __cbbytes += cb.buffer_size;\n'
            '         }',
            'time constant buffer')

    # ---- close out the loop, time the four setters ------------------------
    old = ('   if (num_ssbo)\n'
           '      pipe->set_shader_buffers(pipe, stage, 0, num_ssbo, sb, writable);\n'
           '   if (num_views)\n'
           '      pipe->set_sampler_views(pipe, stage, 0, num_views, 0, false, views);\n'
           '   if (num_images)\n'
           '      pipe->set_shader_images(pipe, stage, 0, num_images, 0, images);\n'
           '   if (num_samplers)\n'
           '      pipe->bind_sampler_states(pipe, stage, 0, num_samplers, samplers);\n')
    # split the four setters so each is timed
    new = ('   __sLoop = prof_ms() - __s0 - __cbLocal;\n'
           '   g_prof.t_loop += __sLoop;\n'
           '   g_prof.t_cb += __cbLocal;\n'
           '   g_prof.n_cb += __ncb;\n'
           '   g_prof.n_cb_user += __nuser;\n'
           '   g_prof.cb_bytes += __cbbytes;\n'
           '\n'
           '   __t0 = prof_ms();\n'
           '   if (num_ssbo)\n'
           '      pipe->set_shader_buffers(pipe, stage, 0, num_ssbo, sb, writable);\n'
           '   g_prof.t_ssbo += prof_ms() - __t0;\n'
           '   __t0 = prof_ms();\n'
           '   if (num_views)\n'
           '      pipe->set_sampler_views(pipe, stage, 0, num_views, 0, false, views);\n'
           '   g_prof.t_views += prof_ms() - __t0;\n'
           '   __t0 = prof_ms();\n'
           '   if (num_images)\n'
           '      pipe->set_shader_images(pipe, stage, 0, num_images, 0, images);\n'
           '   g_prof.t_images += prof_ms() - __t0;\n'
           '   __t0 = prof_ms();\n'
           '   if (num_samplers)\n'
           '      pipe->bind_sampler_states(pipe, stage, 0, num_samplers, samplers);\n'
           '   g_prof.t_samplers += prof_ms() - __t0;\n')
    t = sub(t, old, new, 'setters')

    # ---- fix the geometry probe ------------------------------------------
    t = sub(t, '? (unsigned)((const uint16_t *)__ix)[index_start + __k]\n'
               '                             : (unsigned)((const uint32_t *)__ix)[index_start + __k]);',
            '? (unsigned)((const uint16_t *)__ix)[__k]\n'
            '                             : (unsigned)((const uint32_t *)__ix)[__k]);',
            'geom offset bug')

    t = sub(t, '         printf(" | min %u max %u bias %d generated %d streams %u used %u\\n",\n'
               '                min_index, max_index, draw->base_vertex, render->generated_vertex,\n'
               '                draw->vertex_stream_count, render->vstate.count);\n'
               '      }\n',
            '         printf(" | off %zu min %u max %u bias %d generated %d "\n'
            '                "streams %u used %u", draw->index_buffer_offset,\n'
            '                min_index, max_index, draw->base_vertex,\n'
            '                render->generated_vertex, draw->vertex_stream_count,\n'
            '                render->vstate.count);\n'
            '         if (draw->vertex_stream_count && draw->vertex_streams &&\n'
            '             draw->vertex_streams[0].buffer) {\n'
            '            const struct rwa_vertex_stream *__s = &draw->vertex_streams[0];\n'
            '            const float *__vf = (const float *)((const uint8_t *)\n'
            '                     rwa_buffer_map(__s->buffer) + __s->offset);\n'
            '            printf(" | v0:");\n'
            '            for (unsigned __k = 0; __k < 8; __k++)\n'
            '               printf(" %.4g", __vf[__k]);\n'
            '         }\n'
            '         printf("\\n");\n'
            '      }\n',
            'geom extra')

    io.open(SRC, 'w', encoding='utf-8', newline='').write(t)
    print('patched %s' % SRC)
    for k in ('PROF stage:', 'PROF cbuf:', 'MIN2(left, (size_t)65536)',
              'PROF geom', 'g_prof.t_samplers +='):
        print('  %-34s %d' % (k, t.count(k)))


if __name__ == '__main__':
    main()
