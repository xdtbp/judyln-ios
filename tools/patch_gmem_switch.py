# -*- coding: utf-8 -*-
"""
Chapter 125: make the plug-in's global TU_DEBUG=sysmem a boot-arg switch.

Why this is worth doing (and why the old comment was wrong):

  * judyln_a630_hw_init.inc ALREADY writes UCHE_GMEM_RANGE_MIN=0x100000 /
    MAX=0x1fffff (1 MiB), and judyln_gpu_parameter() reports GMEM_SIZE=1 MiB /
    BASE=0x100000 to match. The old "no UCHE_GMEM_RANGE configuration" claim
    in the plug-in is false.
  * The real reason for sysmem is chapter 67: a BGRA target with backing must
    resolve linear, and the gallium "BGRA->linear + global GMEM" experiment
    broke alpha and dropped 32 -> 16.5 fps. That was freedreno/gallium, and it
    forced GMEM onto EVERY attachment.
  * Turnip instead has its own use_sysmem_rendering() that chooses per
    attachment -- exactly the layering chapter 67 called the correct one
    (backed BGRA -> sysmem, transient/memoryless -> GMEM). A global
    TU_DEBUG=sysmem pins even the transient ones. Turnip's path has never been
    tried separately on this port.

So camtl_gmem=1 leaves TU_DEBUG unset and lets Turnip decide. Default is
byte-for-byte the old behaviour; removing the boot-arg is the whole rollback
(pack_payload.py --remove, no ramdisk rebuild).
"""

import io

P = '/root/judyln-work/metal-ca/judyln_metal_ca.mm'
s = io.open(P, encoding='utf-8').read()


def rep(old, new):
    global s
    assert old in s, 'MISSING:\n' + old[:200]
    assert s.count(old) == 1, 'NOT UNIQUE (%d):\n%s' % (s.count(old), old[:200])
    s = s.replace(old, new, 1)


# 1. a general boot-arg flag reader, next to metal_level()
marker = '''/* The registry entry id of the accelerator service. The runtime stores it; it is part of the'''
helper = '''/* A standalone boot-arg flag, e.g. "camtl_gmem=1". metal_level() above reads the same buffer;
 * a substring match alone is not enough ("camtl_gmem=10" must not count), so both sides of the
 * word are checked. */
static bool
bootarg_flag(const char *flag)
{
    char args[1024];
    size_t size = sizeof args;
    const char *at;
    size_t len;

    if (sysctlbyname("kern.bootargs", args, &size, NULL, 0) != 0 || size == 0) {
        return false;
    }
    if (size >= sizeof args) {
        size = sizeof args - 1;
    }
    args[size] = '\\0';
    len = strlen(flag);
    for (at = args; (at = strstr(at, flag)) != NULL; at += len) {
        if ((at == args || at[-1] == ' ') &&
            (at[len] == '\\0' || at[len] == ' ' || at[len] == '\\n')) {
            return true;
        }
    }
    return false;
}

/* The registry entry id of the accelerator service. The runtime stores it; it is part of the'''
rep(marker, helper)

# 2. replace the wrong comment and the unconditional setenv
old = '''    /* This port's GPU is a630 with no UCHE_GMEM_RANGE configuration, so every pass must render in
     * system memory. m2v_test measured this exact path (chapter 100). */
    setenv("TU_DEBUG", "sysmem", 1);
'''
new = '''    /* Chapter 125. The old comment here said "a630 with no UCHE_GMEM_RANGE configuration" -- that
     * was never true: judyln_a630_hw_init.inc writes GMEM_RANGE_MIN=0x100000 / MAX=0x1fffff
     * (1 MiB) and judyln_gpu_parameter() reports GMEM_SIZE=1 MiB / BASE=0x100000 to match.
     *
     * The real reason for sysmem is chapter 67: a BGRA target with backing has to resolve linear,
     * and the gallium "BGRA->linear + global GMEM" experiment broke alpha and dropped 32 -> 16.5
     * fps. But that was freedreno/gallium and it forced GMEM onto EVERY attachment. Turnip has its
     * own use_sysmem_rendering() that chooses per attachment -- exactly the layering chapter 67
     * called the correct one (backed BGRA -> sysmem, transient/memoryless -> GMEM). A global
     * TU_DEBUG=sysmem pins the transient ones too, and Turnip's own choice has never been tried
     * separately on this port.
     *
     * camtl_gmem=1 leaves TU_DEBUG unset and lets Turnip decide. The default is unchanged. Taking
     * the boot-arg back out is the entire rollback -- no ramdisk rebuild, no re-flash. The log line
     * says which road this process took, so a klog can prove the switch was actually seen. */
    if (bootarg_flag("camtl_gmem=1")) {
        unsetenv("TU_DEBUG");
        NSLog(@"judyln-metal: TU_DEBUG unset (camtl_gmem=1); Turnip picks sysmem/GMEM per attachment");
    } else {
        setenv("TU_DEBUG", "sysmem", 1);
        NSLog(@"judyln-metal: TU_DEBUG=sysmem (default, chapter 67)");
    }
'''
rep(old, new)

io.open(P, 'w', encoding='utf-8', newline='\n').write(s)
print('patched: %d lines' % s.count('\n'))
