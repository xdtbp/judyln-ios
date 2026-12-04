# -*- coding: utf-8 -*-
"""
Round 26 (part 1): remove the per-draw GPU fence wait -- the 1-2 s/frame cause.

Boot log evidence (usb-20261105-231713, cumulative):
  mi8gpu: cost: 3712 submissions: 123809 us in the ring code,
                                  2039445 us flushing 6373984 KB in 4298 calls
Real command encoding: 0.12 s. Cache flushing: 2.04 s / 6.4 GB -> 94% of the time.
There is one flush+fence_finish per draw because rwa_render_draw calls
finish_or_say_why(device, true, "draw", ...) on every invocation, and
finish_or_say_why does pipe->flush + screen->fence_finish(2s).

Metal's -commit already waits once for the WHOLE frame
(waitUntilCompleted -> rwa_finish -> finish_or_say_why). Waiting on every draw
serialises CPU and GPU for no benefit and multiplies the cache flushes by the
number of draws in a frame.

Change: do not wait in rwa_render_draw. Keep the per-DISPATCH wait (compute
callers may read their buffers immediately, and there are few of them) and keep
rwa_finish as the single frame-level barrier.

Only air_metal.c changes. mk-mesa.sh copies tools/mesa/air into the built Mesa
tree, so an incremental AIR=1 build picks this up.
"""
import shutil

SRC = r"\\wsl.localhost\Hackios\root\dipper-xnu\work\hackios\tools\mesa\air\air_metal.c"


def sub(text, old, new, label):
    n = text.count(old)
    assert n == 1, "%s: anchor appears %d times" % (label, n)
    print("  ok  %s" % label)
    return text.replace(old, new)


def main():
    s = open(SRC, encoding="utf-8", newline="").read()
    shutil.copy(SRC, SRC + ".before-perf")
    print("backup: air_metal.c.before-perf")

    old = """   /* Waited for here, on the same grounds as a dispatch: a picture that was never drawn
    * must not read as a result, and this is the call that can say which draw did not
    * come back (docs/air.md section 5). A link error between the stages, which ir3 only
    * finds now, surfaces as this not finishing.
    */
   rc = finish_or_say_why(device, true, "draw", why, why_size);
"""
    new = """   /* NOT waited for here. A render pass has many draws and the caller waits ONCE
    * for the whole frame (-waitUntilCompleted -> rwa_finish). Waiting per draw
    * serialised CPU and GPU and issued one cache flush + fence per draw: the boot
    * log measured 2,039,445 us flushing 6,373,984 KB in 4,298 calls against only
    * 123,809 us of ring code. Commands stay in flight; the frame fence at commit
    * covers all of them, and a shader that never finishes still surfaces there.
    * Compute dispatches keep their wait because their callers may read the
    * mapped buffers immediately.
    */
   rc = 0;
"""
    s = sub(s, old, new, "drop per-draw flush + fence_finish")

    open(SRC, "w", encoding="utf-8", newline="").write(s)
    print("written:", SRC, len(s), "bytes")


if __name__ == "__main__":
    main()
