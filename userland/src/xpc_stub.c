/*
 * xpc_stub: hold the name of a service this port does not have, so that the process asking for it
 * stops asking.
 *
 * What this is for
 * ----------------
 * SpringBoard's telephony client asks launchd for "com.apple.commcenter.xpc" in a tight loop when
 * no modem daemon exists -- the klog of a four-minute run holds ~200,000 "failed lookup" lines for
 * it alone (the rest of the boot's log is ~96% one message repeated, which is what wraps the
 * kernel's log ring and truncates the early output that matters). wifid asks for the same name.
 *
 * A launchd job that claims the name in its MachServices dictionary makes bootstrap_look_up()
 * succeed; the client then connects once instead of retrying forever. This program is that job's
 * program: it creates the listener, accepts every peer, and holds the connection open without
 * answering. Holding is deliberate -- a client wrapped around a live, silent peer waits rather
 * than retries, which is exactly the behaviour that ends the flood. Nothing is sent back because
 * the port has nothing to say: no modem, no call, no SIM.
 *
 * Built as an ordinary dynamic executable (libxpc and libdispatch are in the dyld shared cache),
 * run by /redwood/LaunchDaemons/com.redwood.xpcstub.plist with the MachServices claim.
 *
 * Declarations are hand-written: the Theos SDK this tree builds against carries libSystem's xpc
 * symbols but not <xpc/xpc.h> (inject_fairplay.c hand-declares the one call it needs for the same
 * reason).
 */
#include <dispatch/dispatch.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef void *xpc_object_t;
typedef void *xpc_connection_t;
typedef void (^xpc_handler_t)(xpc_object_t object);

extern xpc_connection_t xpc_connection_create_mach_service(const char *name, dispatch_queue_t targetq, uint64_t flags);
extern void xpc_connection_set_event_handler(xpc_connection_t connection, xpc_handler_t handler);
extern void xpc_connection_resume(xpc_connection_t connection);
extern void xpc_connection_cancel(xpc_connection_t connection);
extern int xpc_get_type(xpc_object_t object);
extern const char *xpc_copy_description(xpc_object_t object);

/* XPC_TYPE_CONNECTION: the type of the value delivered to a listener's handler for each new peer.
 * In xpc/xpc.h it is the address of a private struct; the numeric value is not part of the ABI, so
 * this program does not compare it -- every non-null value a *listener* is handed is a connection. */
#define XPC_CONNECTION_MACH_SERVICE_LISTENER (1ULL << 0)

/*
 * A held peer: its handler does nothing at all. Not even a reply -- a reply would be a fact this
 * port does not have, and an error would invite the retry the whole exercise exists to stop.
 */
static void
hold_peer(xpc_connection_t peer)
{
	xpc_connection_set_event_handler(peer, ^(xpc_object_t __unused message) {
		/* the connection stays open; nothing is said and nothing is closed */
	});
	xpc_connection_resume(peer);
}

int
main(int argc, char **argv)
{
	int held = 0;

	if (argc < 2) {
		fprintf(stderr, "xpc_stub: no service name\n");
		return 2;
	}
	for (int i = 1; i < argc; i++) {
		const char *name = argv[i];
		xpc_connection_t listener = xpc_connection_create_mach_service(name, NULL,
		    XPC_CONNECTION_MACH_SERVICE_LISTENER);

		if (listener == NULL) {
			fprintf(stderr, "xpc_stub: cannot hold \"%s\"\n", name);
			continue;
		}
		xpc_connection_set_event_handler(listener, ^(xpc_object_t event) {
			/* Everything a listener is given for a new peer is a connection. */
			if (event != NULL) {
				hold_peer((xpc_connection_t)event);
			}
		});
		xpc_connection_resume(listener);
		held++;
		printf("xpc_stub: holding \"%s\"\n", name);
		fflush(stdout);
	}
	/*
	 * Holding nothing and then idling for ever is worse than failing: launchd keeps a job that does
	 * nothing, and the log says it started. Exiting says it did not.
	 */
	if (held == 0) {
		fprintf(stderr, "xpc_stub: none of the %d names could be held\n", argc - 1);
		return 1;
	}
	printf("xpc_stub: %d of %d names held\n", held, argc - 1);
	fflush(stdout);
	dispatch_main();
	return 0;
}
