/*
 * Scratch: does `__attribute__((ns_consumed))` on a function-pointer parameter tell ARC that the
 * callee takes the +1 that +alloc produced?  Two functions do exactly the probe's two-step
 * (alloc, then the init-family selector); the only difference is the attribute.  The disassembly
 * of the first must show an objc_release of the alloc'd pointer, the second must not.
 */
#import <Foundation/Foundation.h>
#import <objc/runtime.h>
#import <objc/message.h>

typedef id (*InitPlain)(id, SEL, unsigned);
typedef id (*InitConsumed)(__attribute__((ns_consumed)) id, SEL, unsigned);
typedef id (*AllocFn)(id, SEL);

extern "C" id two_step_plain(Class cls, unsigned port)
{
    AllocFn alloc = (AllocFn)(void *)objc_msgSend;
    InitPlain init = (InitPlain)(void *)objc_msgSend;
    id receiver = alloc((id)cls, sel_getUid("alloc"));
    id device = init(receiver, sel_getUid("initWithAcceleratorPort:"), port);
    return device;
}

extern "C" id two_step_consumed(Class cls, unsigned port)
{
    AllocFn alloc = (AllocFn)(void *)objc_msgSend;
    InitConsumed init = (InitConsumed)(void *)objc_msgSend;
    id receiver = alloc((id)cls, sel_getUid("alloc"));
    id device = init(receiver, sel_getUid("initWithAcceleratorPort:"), port);
    return device;
}
