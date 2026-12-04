#!/usr/bin/env python3
"""Two changes in one build, both in air_metal.c (plus one line in redwoodmetal.m).

1. PERFORMANCE -- the size bind_stage hands freedreno for a constant buffer.

   `air.buffer_size` is missing from the QuartzCore specialized variants, so `r->size`
   is 0 and the upload fell back to 64 KiB. freedreno's upload_user_buffer does
   `u_upload_data(..., cb->buffer_size, ...)` on EVERY set_constant_buffer, and the
   source is a mapping of device memory that reads at about 10 MB/s: measured
   704 KB/frame cost 67 ms, i.e. the same 10.5 MB/s as the 601 ms / 6153 KB frame
   before the clamp. So the number of bytes is the whole cost, and the right number
   is the window the shader actually reads.

   That window is in the shader: every constant load AIR lowers to
   `nir_intrinsic_load_ubo(binding, offset)`, and `offset` is a constant for every
   load that is not indexed. `cb_extents()` walks the stage once at pipeline
   creation and records, per binding, the highest byte touched. A load with a
   computed offset leaves the window unknown for that binding, and the old 64 KiB
   fallback is kept for it.

2. DIAGNOSIS -- the half-filled quad.

   The scan surface holds one constant colour in exactly half its pixels, split
   along the quad's diagonal, and `PROF geom` shows the index list is a clean
   `0 1 2 2 3 0` with min 0 max 3. One of the two triangles is therefore
   collapsing, which happens when one of its three corners lands on another. The
   probe below prints the element layout and the first floats of vertices 0..3 of
   every fetched stream, so the four corners can be compared instead of assumed.

Also widen the picture census in redwoodmetal.m from every 300 frames to every 40,
which is the cadence the scan timing already uses: the only census in the last boot
was frame 1, so nothing was known about the steady-state picture.
"""
import io
import sys

AIR = r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\tools\mesa\air\air_metal.c'
M = r'\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\userland\src\redwoodmetal.m'


def load(path):
    return io.open(path, 'r', encoding='utf-8', newline='').read()


def save(path, text):
    io.open(path, 'w', encoding='utf-8', newline='').write(text)


def sub(text, old, new, label):
    n = text.count(old)
    if n != 1:
        sys.exit("anchor %r matched %d times, expected 1" % (label, n))
    return text.replace(old, new, 1)


# ---------------------------------------------------------------- part A: fields

FIELDS_OLD = """   struct rwa_vertex_state vstate;
};"""

FIELDS_NEW = """   struct rwa_vertex_state vstate;

   /* How far into each [[buffer(n)]] each stage reads, in bytes, from cb_extents()
    * below: 0 when the stage makes no constant-offset load on that index, ~0u when
    * it makes one this cannot see through. Read by bind_stage, which otherwise has
    * to guess, and guessing 64 KiB costs 6 ms a draw at this port's 10 MB/s.
    */
   unsigned frag_cb_extent[PIPE_MAX_CONSTANT_BUFFERS];
   unsigned vert_cb_extent[PIPE_MAX_CONSTANT_BUFFERS];
};"""

# ------------------------------------------------------------- part B: the walk

WALK = """/*
 * HOW MUCH OF EACH CONSTANT BUFFER A STAGE READS, from the stage itself.
 *
 * air_to_nir lowers every constant load to nir_intrinsic_load_ubo(binding, offset)
 * (air_to_nir.c, air_load_ptr's AIR_PTR_UBO case), so the byte offsets are in the
 * NIR and the answer is one pass over the instructions. `extent[n]` is the highest
 * byte touched in [[buffer(n)]], rounded by the caller; 0 means the stage never
 * reads that index with a constant offset, and ~0u means it reads it with a
 * computed one, where no static answer exists and the caller keeps its old bound.
 *
 * This exists because `air.buffer_size` -- Apple's own answer to the same question --
 * is absent from the QuartzCore specialized variants, and bind_stage must hand
 * freedreno a pointer it uploads itself (a6xx bakes the offset into the UBO address,
 * so a 16-byte-aligned Metal offset cannot be used in place). The upload is a memcpy
 * out of device memory at 10 MB/s, measured, so the size is the cost.
 */
static void
cb_extents(nir_shader *nir, unsigned *extent)
{
   memset(extent, 0, sizeof(unsigned) * PIPE_MAX_CONSTANT_BUFFERS);
   if (!nir)
      return;
   nir_foreach_function_impl(impl, nir) {
      nir_foreach_block(block, impl) {
         nir_foreach_instr(instr, block) {
            nir_intrinsic_instr *i;
            unsigned binding, off, end;

            if (instr->type != nir_instr_type_intrinsic)
               continue;
            i = nir_instr_as_intrinsic(instr);
            if (i->intrinsic != nir_intrinsic_load_ubo || i->num_srcs < 2)
               continue;
            if (!nir_src_is_const(i->src[0])) {
               /* the binding itself is computed: nothing can be said about any of
                * them, so every index keeps the old bound
                */
               for (unsigned k = 0; k < PIPE_MAX_CONSTANT_BUFFERS; k++)
                  extent[k] = ~0u;
               continue;
            }
            binding = nir_src_as_uint(i->src[0]);
            if (binding >= PIPE_MAX_CONSTANT_BUFFERS)
               continue;
            if (!nir_src_is_const(i->src[1])) {
               extent[binding] = ~0u;
               continue;
            }
            off = nir_src_as_uint(i->src[1]);
            end = off + i->num_components * (i->dest.ssa.bit_size / 8);
            if (extent[binding] != ~0u && end > extent[binding])
               extent[binding] = end;
         }
      }
   }
}

"""

# --------------------------------------------------------------- part C: the call

CALL_OLD = """   /* Compile both stages now. A failure here is a creation failure and says so; the
    * stages are linked later, at the draw.
    */
   render->fs_cso = make_stage_cso(device, fs, why, why_size);"""

CALL_NEW = """   /* What each stage reads out of each constant buffer, for bind_stage's upload
    * bound. Read here, where both stages' NIR is still in hand and a pipeline is
    * created once.
    */
   cb_extents(fs, render->frag_cb_extent);
   cb_extents(vs, render->vert_cb_extent);

   /* Compile both stages now. A failure here is a creation failure and says so; the
    * stages are linked later, at the draw.
    */
   render->fs_cso = make_stage_cso(device, fs, why, why_size);"""

# ---------------------------------------------------------- part D: the argument

SIG_OLD = """bind_stage(struct rwa_device *device, enum pipe_shader_type stage,
           const struct air_shader_info *info, void **own_sampler,
           const bool *compare_sampler,
           const struct rwa_bindings *bindings, const struct rwa_buffer_bind *table,
           unsigned table_count, const char *name, struct rwa_bound *bound, char *why,
           size_t why_size)
{
   struct pipe_context *pipe = device->pipe;"""

SIG_NEW = """bind_stage(struct rwa_device *device, enum pipe_shader_type stage,
           const struct air_shader_info *info, void **own_sampler,
           const bool *compare_sampler,
           const struct rwa_bindings *bindings, const struct rwa_buffer_bind *table,
           unsigned table_count, const unsigned *extent, const char *name,
           struct rwa_bound *bound, char *why, size_t why_size)
{
   struct pipe_context *pipe = device->pipe;"""

# ------------------------------------------------------------- part E: the bound

WANT_OLD = """            /* A shader with no air.buffer_size used to upload everything left
             * in the buffer here. freedreno copies cb->buffer_size bytes on
             * every set_constant_buffer (u_upload_data), so a multi-megabyte
             * uniform buffer cost 16-30 ms per draw, per stage. 64 KiB is
             * generous for a constant block and bounded; Metal's set*Bytes:
             * is capped at 4 KiB, anything larger is an aligned MTLBuffer.
             */
            size_t want = r->size && r->size <= left
                            ? r->size : MIN2(left, (size_t)65536);
            if (g_prof.frame < 3 && __nuser < 20)
               printf("PROF cbuf: %s stage %d idx %u air_size %u "
                      "buf %zu off %zu left %zu want %zu\\n",
                      name, (int)stage, r->index, r->size, b->size,
                      boffset, left, want);"""

WANT_NEW = """            /* How many bytes to hand the driver, and this is the whole cost of a
             * draw at this port. freedreno copies cb->buffer_size bytes on every
             * set_constant_buffer (upload_user_buffer -> u_upload_data), out of a
             * device mapping that reads at about 10 MB/s: 704 KB a frame measured
             * 67 ms, and 6153 KB measured 601 ms, the same rate both times. So the
             * answer has to be the window the shader reads, in this order:
             *
             *   air.buffer_size, when Apple's metadata carries it   (exact)
             *   cb_extents' answer for this index                   (exact)
             *   64 KiB, when the stage reads it through a computed offset (the
             *           old bound: correct, and only paid where nothing is known)
             *   4 KiB, when the stage makes no constant-offset load on this index
             *           at all -- free to be wrong, and 4 KiB is not a guess that
             *           can hide a real read
             */
            unsigned ext = extent ? extent[r->index] : 0;
            size_t want;

            if (r->size && r->size <= left)
               want = r->size;
            else if (!extent || ext == 0)
               want = MIN2(left, (size_t)4096);
            else if (ext == ~0u)
               want = MIN2(left, (size_t)65536);
            else
               want = MIN2(left, (size_t)((ext + 63u) & ~63u));
            if (g_prof.frame < 3 && __nuser < 20)
               printf("PROF cbuf: %s stage %d idx %u air_size %u ext %u "
                      "buf %zu off %zu left %zu want %zu\\n",
                      name, (int)stage, r->index, r->size, ext, b->size,
                      boffset, left, want);"""

# ------------------------------------------------------------ part F: the callers

CALL_F_OLD = """   if (bind_stage(device, PIPE_SHADER_FRAGMENT, &render->finfo, render->frag_own_sampler,
                  render->frag_compare_sampler,
                  &draw->fragment, draw->fragment_buffer_table, draw->fragment_buffer_table_count,
                  fname, &fbound, why, why_size) != 0)"""

CALL_F_NEW = """   if (bind_stage(device, PIPE_SHADER_FRAGMENT, &render->finfo, render->frag_own_sampler,
                  render->frag_compare_sampler,
                  &draw->fragment, draw->fragment_buffer_table, draw->fragment_buffer_table_count,
                  render->frag_cb_extent, fname, &fbound, why, why_size) != 0)"""

CALL_V_OLD = """       bind_stage(device, PIPE_SHADER_VERTEX, &render->vinfo, render->vert_own_sampler,
                  render->vert_compare_sampler,
                  &draw->vertex, draw->vertex_buffer_table, draw->vertex_buffer_table_count, vname,
                  &vbound, why, why_size) != 0)"""

CALL_V_NEW = """       bind_stage(device, PIPE_SHADER_VERTEX, &render->vinfo, render->vert_own_sampler,
                  render->vert_compare_sampler,
                  &draw->vertex, draw->vertex_buffer_table, draw->vertex_buffer_table_count,
                  render->vert_cb_extent, vname, &vbound, why, why_size) != 0)"""

CALL_C_OLD = """   if (bind_stage(device, PIPE_SHADER_COMPUTE, &compute->info, compute->own_sampler,
                  compute->compare_sampler,
                  bindings, table, table_count, name, &bound, why, why_size) != 0)"""

CALL_C_NEW = """   if (bind_stage(device, PIPE_SHADER_COMPUTE, &compute->info, compute->own_sampler,
                  compute->compare_sampler,
                  bindings, table, table_count, NULL, name, &bound, why, why_size) != 0)"""

# --------------------------------------------------------------- part G: the quad

GEOM_OLD = """         if (draw->vertex_stream_count && draw->vertex_streams &&
             draw->vertex_streams[0].buffer) {
            const struct rwa_vertex_stream *__s = &draw->vertex_streams[0];
            const float *__vf = (const float *)((const uint8_t *)
                     rwa_buffer_map(__s->buffer) + __s->offset);
            printf(" | v0:");
            for (unsigned __k = 0; __k < 8; __k++)
               printf(" %.4g", __vf[__k]);
         }"""

GEOM_NEW = """         /* The four corners, from the buffer the descriptor fetches them out of.
          * `vst` is declared further down, so this reads render->vstate directly.
          */
         {
            const struct rwa_vertex_state *__vs = &render->vstate;

            printf(" | start %u", index_start);
            for (unsigned __e = 0; __e < __vs->count && __e < 16; __e++)
               printf("\\n   PROF elem %u: buffer %u off %u fmt %u attr %u", __e,
                      (unsigned)__vs->element[__e].vertex_buffer_index,
                      __vs->element[__e].src_offset,
                      (unsigned)__vs->element[__e].src_format, __vs->attribute[__e]);
            for (unsigned __k = 0; __k < RWA_MAX_VERTEX_BUFFERS; __k++) {
               const struct rwa_vertex_stream *__s;
               unsigned __nf;

               if (!(__vs->stream_mask & (1u << __k)))
                  continue;
               __s = (__k < draw->vertex_stream_count && draw->vertex_streams)
                        ? &draw->vertex_streams[__k] : NULL;
               if (!__s || !__s->buffer) {
                  printf("\\n   PROF strm %u: nothing bound", __k);
                  continue;
               }
               printf("\\n   PROF strm %u: off %zu stride %u bytes %u pervert %u",
                      __k, __s->offset, __vs->stride[__k], __vs->bytes[__k],
                      (__vs->per_vertex >> __k) & 1u);
               __nf = __vs->bytes[__k] / 4u;
               if (__nf > 8) __nf = 8;
               if (__nf == 0) __nf = 4;
               for (unsigned __vv = 0; __vv < 4; __vv++) {
                  size_t __at = __s->offset +
                                (size_t)__vs->stride[__k] *
                                (size_t)((int)__vv + draw->base_vertex);
                  const float *__f = (const float *)((const uint8_t *)
                                       rwa_buffer_map(__s->buffer) + __at);

                  printf("\\n     PROF v%u:", __vv);
                  for (unsigned __c = 0; __c < __nf; __c++)
                     printf(" %.6g", __f[__c]);
               }
            }
         }"""

# ------------------------------------------------------------- part H: the census

CENSUS_OLD = """	if (gMetalScanBlits <= 3 || (gMetalScanBlits % 300) == 1) {
		const uint32_t *first = (const uint32_t *)scratch;"""

CENSUS_NEW = """	if (gMetalScanBlits <= 3 || (gMetalScanBlits % 40) == 0) {
		const uint32_t *first = (const uint32_t *)scratch;"""


def main():
    air = load(AIR)
    air = sub(air, FIELDS_OLD, FIELDS_NEW, 'rwa_render fields')

    anchor = "/* Clone, finalise and compile one stage, handing the driver a copy it may steal."
    air = sub(air, anchor, WALK + anchor, 'cb_extents insertion')

    air = sub(air, CALL_OLD, CALL_NEW, 'pipeline-creation call')
    air = sub(air, SIG_OLD, SIG_NEW, 'bind_stage signature')
    air = sub(air, WANT_OLD, WANT_NEW, 'upload bound')
    air = sub(air, CALL_F_OLD, CALL_F_NEW, 'fragment call site')
    air = sub(air, CALL_V_OLD, CALL_V_NEW, 'vertex call site')
    air = sub(air, CALL_C_OLD, CALL_C_NEW, 'compute call site')
    air = sub(air, GEOM_OLD, GEOM_NEW, 'quad dump')

    m = load(M)
    m = sub(m, CENSUS_OLD, CENSUS_NEW, 'census cadence')

    save(AIR, air)
    save(M, m)
    print('air_metal.c  %d bytes' % len(air))
    print('redwoodmetal.m %d bytes' % len(m))

    for key in ('cb_extents(fs', 'cb_extents(vs', 'ext == ~0u',
                'render->frag_cb_extent, fname', 'render->vert_cb_extent, vname',
                'PROF elem %u', 'PROF strm %u', 'air_size %u ext %u'):
        print('  %-38s %d' % (key, air.count(key)))
    print('  %-38s %d' % ('census % 40', m.count('gMetalScanBlits % 40')))


if __name__ == '__main__':
    main()
