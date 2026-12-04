#!/usr/bin/env python3
"""Split the one 'bind' bucket of rwa_render_draw into its seven parts, and dump
the index list of the first draws.

The previous boot measured, per draw:

    surface 0.00  fb 0.00  bind 45.07  draw 0.25 ms

so 275 ms of a 277 ms frame is in `bind`, it is per draw rather than per pixel
(a 128x64 target paid the same 33-39 ms), the same shader and the same target
cost 0.01 ms on one draw and 45 ms on the next, and the driver only took two
submissions a frame -- so it is neither a flush nor a clear.  `bind` is however
seven calls wide: viewport, the blend/dsa/rasterizer states, the two shader
binds, the vertex elements and streams, the fragment stage's textures and
constants, the vertex stage's, and pipe->clear.  This times each of them
separately, so the next boot names the one instead of narrowing the set.

The same build also prints the index list of the first draws.  The character
thumbnail of the scan surface was an exact half-screen triangle, corner to
corner, with the other half a constant colour: that is one of the two triangles
of a full-screen quad going missing, and the index list says whether the six
indices are the two triangles of a quad or something else.

Anchored and asserted: nothing is written unless every anchor matched exactly
once.  Run it again and it refuses.
"""
import io
import sys

SRC = (r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios'
       r'\tools\mesa\air\air_metal.c')

MARK = 'PROF bindsplit'


def sub(text, old, new, what):
    n = text.count(old)
    if n != 1:
        sys.exit('%s: anchor matched %d times, wanted 1\n  %r' % (what, n, old[:120]))
    return text.replace(old, new, 1)


def main():
    t = io.open(SRC, encoding='utf-8', newline='').read()

    if MARK in t:
        sys.exit('already applied')

    # --- the counters -------------------------------------------------------
    t = sub(t, '   double t_bind, t_draw, t_total;\n',
            '   double t_bind, t_draw, t_total;\n'
            '   double t_vp, t_state, t_shader, t_vbuf, t_texf, t_texv, t_clear;\n',
            'prof struct')

    # --- the frame report ---------------------------------------------------
    t = sub(t, '          g_prof.slow_i, g_prof.slow_ms);\n}\n',
            '          g_prof.slow_i, g_prof.slow_ms);\n'
            '   printf("PROF bindsplit: vp %.1f state %.1f shader %.1f vbuf %.1f "\n'
            '          "texF %.1f texV %.1f clear %.1f ms\\n",\n'
            '          g_prof.t_vp, g_prof.t_state, g_prof.t_shader, g_prof.t_vbuf,\n'
            '          g_prof.t_texf, g_prof.t_texv, g_prof.t_clear);\n}\n',
            'prof report')

    # --- the timers ---------------------------------------------------------
    t = sub(t, '   double __p0 = prof_ms(), __p1 = __p0, __p2 = __p0, __p3 = __p0, __p4 = __p0;',
            '   double __p0 = prof_ms(), __p1 = __p0, __p2 = __p0, __p3 = __p0, __p4 = __p0;\n'
            '   double __b1 = __p0, __b2 = __p0, __b3 = __p0;\n'
            '   double __b4 = __p0, __b5 = __p0, __b6 = __p0;',
            'prof locals')

    t = sub(t, '   pipe->bind_blend_state(pipe, render->blend);',
            '   __b1 = prof_ms();\n   pipe->bind_blend_state(pipe, render->blend);',
            'timer vp')

    t = sub(t, '   pipe->bind_vs_state(pipe, render->vs_cso);',
            '   __b2 = prof_ms();\n   pipe->bind_vs_state(pipe, render->vs_cso);',
            'timer state')

    t = sub(t, '   pipe->bind_vertex_elements_state(pipe, render->velem);',
            '   __b3 = prof_ms();\n   pipe->bind_vertex_elements_state(pipe, render->velem);',
            'timer shader')

    t = sub(t, '   struct rwa_bound fbound = { 0 }, vbound = { 0 };',
            '   __b4 = prof_ms();\n   struct rwa_bound fbound = { 0 }, vbound = { 0 };',
            'timer vbuf')

    t = sub(t, '   if (!render->generated_vertex &&\n'
               '       bind_stage(device, PIPE_SHADER_VERTEX,',
            '   __b5 = prof_ms();\n'
            '   if (!render->generated_vertex &&\n'
            '       bind_stage(device, PIPE_SHADER_VERTEX,',
            'timer texf')

    t = sub(t, '   {\n      union pipe_color_union clear;',
            '   __b6 = prof_ms();\n   {\n      union pipe_color_union clear;',
            'timer texv')

    # --- accumulate ---------------------------------------------------------
    t = sub(t, '         g_prof.t_bind += __p3 - __p2;\n',
            '         g_prof.t_bind += __p3 - __p2;\n'
            '         g_prof.t_vp += __b1 - __p2;\n'
            '         g_prof.t_state += __b2 - __b1;\n'
            '         g_prof.t_shader += __b3 - __b2;\n'
            '         g_prof.t_vbuf += __b4 - __b3;\n'
            '         g_prof.t_texf += __b5 - __b4;\n'
            '         g_prof.t_texv += __b6 - __b5;\n'
            '         g_prof.t_clear += __p3 - __b6;\n',
            'accumulate')

    # --- per draw print -----------------------------------------------------
    old = ('                   __sametarget ? "same" : "NEW");\n'
           '         }\n')
    new = ('                   __sametarget ? "same" : "NEW");\n'
           '            printf("PROF bindsplit %u.%u: vp %.2f state %.2f shader %.2f "\n'
           '                   "vbuf %.2f texF %.2f texV %.2f clear %.2f ms\\n",\n'
           '                   g_prof.frame, g_prof.draws, __b1 - __p2, __b2 - __b1,\n'
           '                   __b3 - __b2, __b4 - __b3, __b5 - __b4, __b6 - __b5,\n'
           '                   __p3 - __b6);\n'
           '         }\n')
    t = sub(t, old, new, 'draw print')

    # --- index dump ---------------------------------------------------------
    old = ('      index_range((const uint8_t *)rwa_buffer_map(draw->index_buffer) +\n'
           '                  draw->index_buffer_offset, draw->vertex_count, index_size, &min_index,\n'
           '                  &max_index);\n')
    new = old + (
        '      if (g_prof.frame < 6 && g_prof.draws < 24) {\n'
        '         const uint8_t *__ix = (const uint8_t *)rwa_buffer_map(draw->index_buffer) +\n'
        '                               draw->index_buffer_offset;\n'
        '         unsigned __n = draw->vertex_count < 8 ? draw->vertex_count : 8;\n'
        '         printf("PROF geom %u.%u: %s, %u indices of %u bytes:", g_prof.frame,\n'
        '                g_prof.draws + 1, fname, draw->vertex_count, index_size);\n'
        '         for (unsigned __k = 0; __k < __n; __k++)\n'
        '            printf(" %u", index_size == 2\n'
        '                             ? (unsigned)((const uint16_t *)__ix)[index_start + __k]\n'
        '                             : (unsigned)((const uint32_t *)__ix)[index_start + __k]);\n'
        '         printf(" | min %u max %u bias %d generated %d streams %u used %u\\n",\n'
        '                min_index, max_index, draw->base_vertex, render->generated_vertex,\n'
        '                draw->vertex_stream_count, render->vstate.count);\n'
        '      }\n')
    t = sub(t, old, new, 'index dump')

    io.open(SRC, 'w', encoding='utf-8', newline='').write(t)
    print('patched %s' % SRC)
    for k in ('PROF bindsplit', 'PROF geom', 'g_prof.t_clear', '__b6 = prof_ms()'):
        print('  %-20s %d' % (k, t.count(k)))


if __name__ == '__main__':
    main()
