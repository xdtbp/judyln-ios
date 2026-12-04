/*
 * net_test: bring the network interface up the way iOS itself would, and see whether iOS can
 * use it. Each step is one layer of what a stock application needs:
 *
 * usage: net_test STEP...
 *   show                  the interfaces and their addresses, as the kernel has them
 *   store [PATTERN]       what configd has in its dynamic store (default: everything under
 *                         State:/Network and Setup:/Network)
 *   dhcp IF               ask configd's IPConfiguration plugin to configure IF by DHCP
 *   waitaddr IF SECONDS   wait until IF has an IPv4 address
 *   resolve NAME          getaddrinfo(): the question goes to mDNSResponder, which asks the
 *                         servers configd has told it about
 *   tcp HOST PORT         connect a socket, send an HTTP request, show the first line of the answer
 *   fetch URL             the same through CFNetwork (NSURLSession): for https this is TLS, the
 *                         system's trust store and trustd as well. The status, the length, an HTML
 *                         title if there is one, and the answer's own "x-" headers -- where Apple's
 *                         services say what they decided (X-Set-Apple-Store-Front; rc.jobs.store)
 *   reach NAME            what SCNetworkReachability says: the question applications ask first
 *   wait SECONDS
 *   wifi                  what the job com.redwood.wifi runs in every image: if the kernel was
 *                         started with wifi=1, wait for the radio's interface (en0) to appear,
 *                         and ask for it to be configured by DHCP ("dhcp en0") only if configd
 *                         has no network service of its own for it; else nothing
 *   watch SECONDS         for so long, say when configd's store changes what tells an interface's
 *                         state: State:/Network/Service/.../IPv4, State:/Network/Interface/en0/...,
 *                         State:/Network/Global/IPv4 (the key, whether it is there, the names in it;
 *                         no addresses)
 *   wrongjoin             ask the radio to join the network it is on with a passphrase that is
 *                         wrong on purpose, through the request wifid uses (Apple80211's
 *                         ASSOCIATE), and say what the kernel answers: Apple80211's result number
 *                         (21: a wrong passphrase) and how long it took. The network's name is
 *                         the kernel's (its SSID request) and is not printed.
 *
 * The interface QEMU's network gives (en0, bsd/dev/redwood_net.c) has no IOKit object behind it,
 * and configd makes its network services out of those. (The phone's radio has one now:
 * iokit/Kernel/RedwoodWLAN.cpp, and configd makes a "Wi-Fi" service of it by itself.) But the
 * plugin that does the configuring keeps its own list
 * of interfaces, straight from the kernel, and has a Mach interface of its own, the one the
 * "ipconfig" command of macOS uses ("ipconfig set en0 DHCP"; the command itself is not part of
 * iOS). "dhcp" is one of its calls: the plugin makes a service for the interface that exists in
 * no preferences file, runs DHCP, and publishes what it learns; the rest of configd then treats
 * it like any other service.
 * (Not "ipconfig set", the first call one thinks of: the service that one makes is gone at
 * configd's next look at its configuration, half a second later at boot, and the protocol is
 * detached from the interface again. "ipconfig setservice" makes one that stays.)
 */
#import <Foundation/Foundation.h>
#include <SystemConfiguration/SCNetworkReachability.h>
#include <arpa/inet.h>
#include <errno.h>
#include <ifaddrs.h>
#include <mach/mach.h>
#include <mach/task.h>
#include <mach/thread_act.h>
#include <sys/sysctl.h>
#include <mach/mach_time.h>
#include <net/if.h>
#include <net/if_dl.h>
#include <netdb.h>
#include <netinet/in.h>
#include <Network/Network.h>
#include <dlfcn.h>
#include <fcntl.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

/* (sys/kern_event.h and sys/sys_domain.h are not in the iOS SDK) */
#ifndef SYSPROTO_EVENT
#define SYSPROTO_EVENT 1
#endif
#define KEV_VENDOR_APPLE 1
#define KEV_ANY_SUBCLASS 0
struct kev_request {
	uint32_t vendor_code, kev_class, kev_subclass;
};
struct kern_event_msg {
	uint32_t total_size, vendor_code, kev_class, kev_subclass, id, event_code;
	uint32_t event_data[1];
};
#define SIOCSKEVFILT _IOW('e', 2, struct kev_request)


/* not in the iOS SDK's headers, in the libraries all the same */
extern mach_port_t bootstrap_port;
extern kern_return_t bootstrap_look_up(mach_port_t bootstrap, const char *name, mach_port_t *service);
typedef const struct __SCDynamicStore *SCDynamicStoreRef;
extern SCDynamicStoreRef SCDynamicStoreCreate(CFAllocatorRef allocator, CFStringRef name, void *callout, void *context);
extern CFArrayRef SCDynamicStoreCopyKeyList(SCDynamicStoreRef store, CFStringRef pattern);
extern CFPropertyListRef SCDynamicStoreCopyValue(SCDynamicStoreRef store, CFStringRef key);
extern Boolean SCDynamicStoreSetNotificationKeys(SCDynamicStoreRef store, CFArrayRef keys, CFArrayRef patterns);
extern CFRunLoopSourceRef SCDynamicStoreCreateRunLoopSource(CFAllocatorRef allocator, SCDynamicStoreRef store, CFIndex order);

static double
seconds(void)
{
	static mach_timebase_info_data_t base;

	if (base.denom == 0) {
		mach_timebase_info(&base);
	}
	return (double)mach_absolute_time() * base.numer / base.denom / 1e9;
}

/* ---- show ------------------------------------------------------------------------------------------ */

static bool
show(const char *only, bool quiet)
{
	struct ifaddrs *list, *a;
	bool has_ipv4 = false;
	char text[64];

	if (getifaddrs(&list) != 0) {
		perror("net_test: getifaddrs");
		return false;
	}
	for (a = list; a != NULL; a = a->ifa_next) {
		if (a->ifa_addr == NULL || (only != NULL && strcmp(a->ifa_name, only) != 0)) {
			continue;
		}
		if (a->ifa_addr->sa_family == AF_LINK) {
			struct sockaddr_dl *dl = (struct sockaddr_dl *)a->ifa_addr;
			const unsigned char *m = (const unsigned char *)LLADDR(dl);

			if (quiet) {
				continue;
			}
			printf("net_test: %s: flags %#x%s%s, type %#x", a->ifa_name, a->ifa_flags, (a->ifa_flags & IFF_UP) ? " up" : "",
			    (a->ifa_flags & IFF_RUNNING) ? " running" : "", dl->sdl_type);
			if (dl->sdl_alen == 6) {
				printf(", address %02x:%02x:%02x:%02x:%02x:%02x", m[0], m[1], m[2], m[3], m[4], m[5]);
			}
			printf("\n");
		} else if (a->ifa_addr->sa_family == AF_INET) {
			struct sockaddr_in *in = (struct sockaddr_in *)a->ifa_addr, *mask = (struct sockaddr_in *)a->ifa_netmask;

			has_ipv4 = true;
			if (!quiet) {
				printf("net_test: %s: inet %s", a->ifa_name, inet_ntop(AF_INET, &in->sin_addr, text, sizeof(text)));
				printf(" netmask %s\n", mask ? inet_ntop(AF_INET, &mask->sin_addr, text, sizeof(text)) : "?");
			}
		} else if (a->ifa_addr->sa_family == AF_INET6 && !quiet) {
			struct sockaddr_in6 *in6 = (struct sockaddr_in6 *)a->ifa_addr;

			printf("net_test: %s: inet6 %s\n", a->ifa_name, inet_ntop(AF_INET6, &in6->sin6_addr, text, sizeof(text)));
		}
	}
	freeifaddrs(list);
	return has_ipv4;
}

/* ---- store ----------------------------------------------------------------------------------------- */

static void
store(const char *pattern)
{
	SCDynamicStoreRef session = SCDynamicStoreCreate(NULL, CFSTR("net_test"), NULL, NULL);
	NSString *wanted = pattern ? @(pattern) : @"(State|Setup):/Network/.*";
	NSArray *keys;

	if (session == NULL) {
		printf("net_test: store: no session with configd\n");
		return;
	}
	keys = CFBridgingRelease(SCDynamicStoreCopyKeyList(session, (__bridge CFStringRef)wanted));
	printf("net_test: store: %lu keys match %s\n", (unsigned long)keys.count, wanted.UTF8String);
	for (NSString *key in [keys sortedArrayUsingSelector:@selector(compare:)]) {
		id value = CFBridgingRelease(SCDynamicStoreCopyValue(session, (__bridge CFStringRef)key));
		NSString *text = [[[value description] componentsSeparatedByCharactersInSet:NSCharacterSet.whitespaceAndNewlineCharacterSet]
		    componentsJoinedByString:@" "];

		while ([text containsString:@"  "]) {
			text = [text stringByReplacingOccurrencesOfString:@"  " withString:@" "];
		}
		printf("net_test:   %s = %s\n", key.UTF8String, text.length > 400 ? [text substringToIndex:400].UTF8String : text.UTF8String);
	}
	CFRelease(session);
}

/* ---- dhcp ------------------------------------------------------------------------------------------ */

/*
 * The one call of the plugin's interface that is needed, written out by hand (bootp's
 * ipconfig.defs, subsystem 20000, the twelfth routine):
 *   routine ipconfig_set_service(server; name : array[16] of char; method_data : ^array[] of byte;
 *                                out serviceID : array[128] of char; out status : int)
 * method_data is a property list, { ConfigMethod = DHCP }, sent out of line. Only root may ask.
 */
#pragma pack(push, 4)
struct set_request {
	mach_msg_header_t head;
	mach_msg_body_t body;
	mach_msg_ool_descriptor_t method;
	NDR_record_t ndr;
	char name[16];
	mach_msg_type_number_t method_length;
};
struct set_reply {
	mach_msg_header_t head;
	NDR_record_t ndr;
	kern_return_t result;
	char service[128];
	int status;
	mach_msg_max_trailer_t trailer;
};
#pragma pack(pop)

static void
dhcp(const char *interface)
{
	static const char *const statuses[] = { "done", "permission denied", "no such interface", "invalid parameter",
		                                "invalid operation", "allocation failed", "internal error", "not supported" };
	NSData *method = [NSPropertyListSerialization dataWithPropertyList:@{ @"ConfigMethod": @"DHCP" }
	    format:NSPropertyListBinaryFormat_v1_0 options:0 error:NULL];
	mach_port_t server = MACH_PORT_NULL, reply_port = mig_get_reply_port();
	union {
		struct set_request request;
		struct set_reply reply;
	} message;
	kern_return_t result;

	result = bootstrap_look_up(bootstrap_port, "com.apple.network.IPConfiguration", &server);
	if (result != KERN_SUCCESS) {
		printf("net_test: dhcp: configd's IPConfiguration is not there: %#x\n", result);
		return;
	}
	memset(&message, 0, sizeof(message));
	message.request.head.msgh_bits = MACH_MSGH_BITS_COMPLEX | MACH_MSGH_BITS(MACH_MSG_TYPE_COPY_SEND, MACH_MSG_TYPE_MAKE_SEND_ONCE);
	message.request.head.msgh_size = sizeof(message.request);
	message.request.head.msgh_remote_port = server;
	message.request.head.msgh_local_port = reply_port;
	message.request.head.msgh_id = 20011;
	message.request.body.msgh_descriptor_count = 1;
	message.request.method.address = (void *)method.bytes;
	message.request.method.size = (mach_msg_size_t)method.length;
	message.request.method.deallocate = FALSE;
	message.request.method.copy = MACH_MSG_VIRTUAL_COPY;
	message.request.method.type = MACH_MSG_OOL_DESCRIPTOR;
	message.request.ndr = NDR_record;
	strlcpy(message.request.name, interface, sizeof(message.request.name));
	message.request.method_length = (mach_msg_type_number_t)method.length;
	result = mach_msg(&message.request.head, MACH_SEND_MSG | MACH_RCV_MSG, sizeof(message.request), sizeof(message), reply_port,
	    MACH_MSG_TIMEOUT_NONE, MACH_PORT_NULL);
	if (result != KERN_SUCCESS) {
		printf("net_test: dhcp: the message did not go through: %#x\n", result);
	} else if (message.reply.result != KERN_SUCCESS) {
		printf("net_test: dhcp: IPConfiguration does not take the message: %d\n", message.reply.result);
	} else {
		int status = message.reply.status;

		message.reply.service[sizeof(message.reply.service) - 1] = 0;
		printf("net_test: dhcp: IPConfiguration says of \"setservice %s DHCP\": %d (%s), service %s\n", interface, status,
		    status >= 0 && status < 8 ? statuses[status] : "?", message.reply.service);
	}
}

/* ---- resolve, tcp ---------------------------------------------------------------------------------- */

static bool
resolve(const char *name, char *first, size_t size)
{
	struct addrinfo hints = { .ai_socktype = SOCK_STREAM }, *list = NULL, *a;
	double start = seconds();
	int error = getaddrinfo(name, NULL, &hints, &list);
	char text[64];

	if (error != 0) {
		printf("net_test: resolve %s: %s (after %.2f s)\n", name, gai_strerror(error), seconds() - start);
		return false;
	}
	printf("net_test: resolve %s, %.2f s:", name, seconds() - start);
	for (a = list; a != NULL; a = a->ai_next) {
		void *address = a->ai_family == AF_INET ? (void *)&((struct sockaddr_in *)a->ai_addr)->sin_addr :
		    (void *)&((struct sockaddr_in6 *)a->ai_addr)->sin6_addr;

		printf(" %s", inet_ntop(a->ai_family, address, text, sizeof(text)));
		if (a->ai_family == AF_INET && first != NULL && first[0] == 0) {
			strlcpy(first, text, size);
		}
	}
	printf("\n");
	freeaddrinfo(list);
	return true;
}

static void
tcp(const char *host, const char *port)
{
	struct addrinfo hints = { .ai_family = AF_INET, .ai_socktype = SOCK_STREAM }, *list = NULL;
	char request[256], answer[2048], *end;
	double start = seconds();
	ssize_t n, total = 0;
	int s, error;

	error = getaddrinfo(host, port, &hints, &list);
	if (error != 0) {
		printf("net_test: tcp %s: %s\n", host, gai_strerror(error));
		return;
	}
	s = socket(AF_INET, SOCK_STREAM, 0);
	if (s < 0 || connect(s, list->ai_addr, list->ai_addrlen) != 0) {
		printf("net_test: tcp %s port %s: %s (after %.2f s)\n", host, port, strerror(errno), seconds() - start);
		freeaddrinfo(list);
		return;
	}
	printf("net_test: tcp %s port %s: connected in %.2f s\n", host, port, seconds() - start);
	snprintf(request, sizeof(request), "GET / HTTP/1.0\r\nHost: %s\r\nUser-Agent: net_test\r\n\r\n", host);
	write(s, request, strlen(request));
	answer[0] = 0;
	while ((n = read(s, total == 0 ? answer : request, total == 0 ? sizeof(answer) - 1 : sizeof(request))) > 0) {
		if (total == 0) {
			answer[n] = 0;
		}
		total += n;
	}
	if ((end = strpbrk(answer, "\r\n")) != NULL) {
		*end = 0;
	}
	printf("net_test: tcp %s: %zd bytes in %.2f s, the answer begins \"%s\"\n", host, total, seconds() - start, answer);
	close(s);
	freeaddrinfo(list);
}

/* ---- fetch, reach ---------------------------------------------------------------------------------- */

static void
fetch(const char *address)
{
	NSURL *url = [NSURL URLWithString:@(address)];
	NSURLSessionConfiguration *configuration = NSURLSessionConfiguration.ephemeralSessionConfiguration;
	dispatch_semaphore_t done = dispatch_semaphore_create(0);
	double start = seconds();

	configuration.timeoutIntervalForRequest = 60;
	[[[NSURLSession sessionWithConfiguration:configuration] dataTaskWithURL:url
	    completionHandler:^(NSData *data, NSURLResponse *response, NSError *error) {
		if (error != nil) {
			printf("net_test: fetch %s: FAILED after %.2f s: %s (%s %ld)\n", address, seconds() - start,
			    error.localizedDescription.UTF8String, error.domain.UTF8String, (long)error.code);
		} else {
			NSString *text = [[NSString alloc] initWithData:data encoding:NSUTF8StringEncoding];
			NSRange title = [text rangeOfString:@"<title>"], close = [text rangeOfString:@"</title>"];

			NSDictionary *headers = [(NSHTTPURLResponse *)response allHeaderFields];

			printf("net_test: fetch %s: status %ld, %lu bytes in %.2f s", address,
			    (long)((NSHTTPURLResponse *)response).statusCode, (unsigned long)data.length, seconds() - start);
			if (title.location != NSNotFound && close.location != NSNotFound && close.location > title.location) {
				printf(", title \"%s\"", [text substringWithRange:NSMakeRange(NSMaxRange(title),
				    close.location - NSMaxRange(title))].UTF8String);
			}
			printf("\n");
			/* The answer's own "x-" headers, which are where Apple's services say what they decided: a bag
			   request made with no storefront comes back with X-Set-Apple-Store-Front, and that header is
			   the whole question for the App Store (see rc.jobs.store). Nothing else is printed: a header
			   of ours could carry a token. */
			for (NSString *name in headers) {
				if ([name rangeOfString:@"x-" options:NSCaseInsensitiveSearch | NSAnchoredSearch].location == 0) {
					printf("net_test: fetch %s: %s: %.200s\n", address, name.UTF8String,
					    [headers[name] description].UTF8String);
				}
			}
		}
		dispatch_semaphore_signal(done);
	}] resume];
	if (dispatch_semaphore_wait(done, dispatch_time(DISPATCH_TIME_NOW, 90 * NSEC_PER_SEC)) != 0) {
		printf("net_test: fetch %s: no answer and no error in 90 s\n", address);
	}
}

static void
reach(const char *name)
{
	SCNetworkReachabilityRef target = SCNetworkReachabilityCreateWithName(NULL, name);
	SCNetworkReachabilityFlags flags = 0;

	if (target == NULL || !SCNetworkReachabilityGetFlags(target, &flags)) {
		printf("net_test: reach %s: no answer\n", name);
	} else {
		printf("net_test: reach %s: flags %#x:%s%s%s%s\n", name, flags, (flags & kSCNetworkReachabilityFlagsReachable) ?
		    " reachable" : " NOT reachable", (flags & kSCNetworkReachabilityFlagsConnectionRequired) ? ", connection required" : "",
		    (flags & kSCNetworkReachabilityFlagsIsWWAN) ? ", cellular" : "",
		    (flags & kSCNetworkReachabilityFlagsIsDirect) ? ", direct" : "");
	}
	if (target != NULL) {
		CFRelease(target);
	}
}

/*
 * With wifi=1 among the kernel's arguments: wait for en0, and for configd's own network service for
 * it ("Wi-Fi", made of the radio's IOKit objects, iokit/Kernel/RedwoodWLAN.cpp). That service runs
 * DHCP by itself, and it has to be the one that does: wifid takes the interface for usable only
 * when the address appears under a service whose settings name en0, and the service "dhcp en0"
 * makes has none (Settings then shows a spinner where the tick belongs). Only a kernel without
 * those IOKit objects gets the call.
 */
static void
wifi(void)
{
	char arguments[1024] = "";
	size_t size = sizeof(arguments) - 1;
	double start = seconds();
	bool wanted = false, there = false;

	if (sysctlbyname("kern.bootargs", arguments, &size, NULL, 0) != 0) {
		return;
	}
	for (const char *word = strtok(arguments, " "); word != NULL; word = strtok(NULL, " ")) {
		wanted |= strcmp(word, "wifi=1") == 0;
		/* Mi 8 (WCN3990 under ath10k): the radio is mi8_rproc.c's, after the modem, about 160 s in */
		wanted |= strncmp(word, "wifi_lx=", 8) == 0 && strcmp(word + 8, "0") != 0;
	}
	if (!wanted) {
		return;
	}
	while (!(there = if_nametoindex("en0") != 0) && seconds() - start < 300) {
		usleep(500000);
	}
	if (!there) {
		printf("net_test: wifi: no en0 after %.0f s: the radio has not come up\n", seconds() - start);
		return;
	}
	printf("net_test: wifi: en0 is there after %.1f s\n", seconds() - start);
	for (;;) {
		SCDynamicStoreRef session = SCDynamicStoreCreate(NULL, CFSTR("net_test"), NULL, NULL);
		NSArray *keys = session ? CFBridgingRelease(SCDynamicStoreCopyKeyList(session, CFSTR("Setup:/Network/Service/[^/]+/Interface"))) : nil;
		bool configd_has_it = false;

		for (NSString *key in keys) {
			NSDictionary *interface = CFBridgingRelease(SCDynamicStoreCopyValue(session, (__bridge CFStringRef)key));

			configd_has_it |= [interface isKindOfClass:NSDictionary.class] && [interface[@"DeviceName"] isEqual:@"en0"];
		}
		if (session != NULL) {
			CFRelease(session);
		}
		if (configd_has_it) {
			printf("net_test: wifi: configd has a network service for en0 after %.1f s: it configures it itself\n", seconds() - start);
			return;
		}
		if (seconds() - start > 30) {
			break;
		}
		usleep(500000);
	}
	printf("net_test: wifi: configd has no network service for en0 (a kernel without its IOKit objects): DHCP asked for\n");
	dhcp("en0");
}

/* ---- path ------------------------------------------------------------------------------------------- */

/*
 * What an application is told about the network: Network.framework's path (what NWPathMonitor shows Music,
 * Safari and the status bar's data). EXP-0226: Music says "You are offline" with Wi-Fi joined and DHCP done.
 */
static void
path_look(double seconds)
{
	dispatch_queue_t queue = dispatch_queue_create("net_test.path", DISPATCH_QUEUE_SERIAL);
	nw_path_monitor_t monitor = nw_path_monitor_create();

	nw_path_monitor_set_queue(monitor, queue);
	nw_path_monitor_set_update_handler(monitor, ^(nw_path_t path) {
		nw_path_status_t status = nw_path_get_status(path);
		NSMutableString *interfaces = [NSMutableString string];

		nw_path_enumerate_interfaces(path, ^bool (nw_interface_t interface) {
			[interfaces appendFormat:@" %s(type %d)", nw_interface_get_name(interface), (int)nw_interface_get_type(interface)];
			return true;
		});
		printf("net_test: path: status %d (1 satisfied, 2 unsatisfied, 3 satisfiable); wifi %d cellular %d wired %d; ipv4 %d ipv6 %d dns %d; "
		    "expensive %d constrained %d; interfaces:%s\n", (int)status, nw_path_uses_interface_type(path, nw_interface_type_wifi),
		    nw_path_uses_interface_type(path, nw_interface_type_cellular), nw_path_uses_interface_type(path, nw_interface_type_wired),
		    nw_path_has_ipv4(path), nw_path_has_ipv6(path), nw_path_has_dns(path), nw_path_is_expensive(path),
		    nw_path_is_constrained(path), interfaces.UTF8String);
	});
	nw_path_monitor_start(monitor);
	usleep((useconds_t)(seconds * 1e6));
	nw_path_monitor_cancel(monitor);
}

/* ---- kev ----------------------------------------------------------------------------------------------- */

/*
 * EXP-0230: listen the way IO80211.framework does (a PF_SYSTEM kernel-event socket, class 6 = IEEE 802.11), and
 * count the events by number for some seconds: do the link-quality events (39) reach user space?
 */
static void
kev_look(double length)
{
	int fd = socket(PF_SYSTEM, SOCK_RAW, SYSPROTO_EVENT);
	struct kev_request request = { .vendor_code = KEV_VENDOR_APPLE, .kev_class = 6, .kev_subclass = KEV_ANY_SUBCLASS };
	unsigned counts[256] = { 0 }, sizes[256] = { 0 };
	double start = seconds();
	char buffer[4096];

	if (fd < 0 || ioctl(fd, SIOCSKEVFILT, &request) != 0) {
		printf("net_test: kev: no socket (%d)\n", errno);
		return;
	}
	fcntl(fd, F_SETFL, O_NONBLOCK);
	while (seconds() - start < length) {
		ssize_t got = recv(fd, buffer, sizeof(buffer), 0);

		if (got >= (ssize_t)sizeof(struct kern_event_msg)) {
			struct kern_event_msg *message = (struct kern_event_msg *)buffer;

			if (message->event_code < 256) {
				counts[message->event_code]++;
				sizes[message->event_code] = message->total_size;
			}
		} else {
			usleep(100000);
		}
	}
	for (unsigned code = 0; code < 256; code++) {
		if (counts[code] != 0) {
			printf("net_test: kev: event %u: %u times, %u bytes in all\n", code, counts[code], sizes[code]);
		}
	}
	printf("net_test: kev: %.0f s listened\n", length);
	close(fd);
}

/* ---- gestalt ------------------------------------------------------------------------------------------ */

/* EXP-0234: what MobileGestalt says of the screen: a wide-gamut one makes WebKit draw its tiles in 10-bit surfaces we do not have */
static void
gestalt_look(void)
{
	void *handle = dlopen("/usr/lib/libMobileGestalt.dylib", RTLD_NOW);
	CFTypeRef (*copy)(CFStringRef) = handle ? (CFTypeRef (*)(CFStringRef))dlsym(handle, "MGCopyAnswer") : NULL;
	const char *keys[] = { "HasExtendedColorDisplay", "main-screen-scale", "main-screen-width", "main-screen-height", "DeviceSupportsP3", "ArtworkDeviceSubType" };

	if (copy == NULL) {
		printf("net_test: gestalt: no MGCopyAnswer\n");
		return;
	}
	for (unsigned i = 0; i < sizeof(keys) / sizeof(keys[0]); i++) {
		CFStringRef key = CFStringCreateWithCString(NULL, keys[i], kCFStringEncodingUTF8);
		CFTypeRef answer = copy(key);
		NSString *text = answer ? [(__bridge id)answer description] : @"(none)";

		printf("net_test: gestalt: %s = %s\n", keys[i], text.UTF8String);
		if (answer) {
			CFRelease(answer);
		}
		CFRelease(key);
	}
}

/* ---- samples ------------------------------------------------------------------------------------------ */

/*
 * EXP-0235: where the threads of a hung program stand, as sample(1) shows it: the registers of each thread of every process whose
 * name has one of the NEEDLES, and the frame-pointer chain behind them; each address named by dladdr() here -- the shared cache is at
 * the same address in every process. Each process is looked at at most three times.
 */
extern kern_return_t task_read_for_pid(mach_port_t target, int pid, mach_port_t *task);
extern kern_return_t task_inspect_for_pid(mach_port_t target, int pid, mach_port_t *task);

static void
sample_one(pid_t pid, const char *comm)
{
	task_t task = MACH_PORT_NULL;
	thread_act_array_t threads = NULL;
	mach_msg_type_number_t count = 0;
	kern_return_t kr, results[3];
	const char *kinds[3] = { "task_for_pid", "task_read_for_pid", "task_inspect_for_pid" };
	unsigned kind;

	for (kind = 0; kind < 3; kind++) {
		task = MACH_PORT_NULL;
		/*
		 * EXP-0235 e: the read port only. With cs_relax_platform_task_ports=1 a control port of another task would get through
		 * task_for_pid, and using it without Developer Mode panics the kernel (task_conversion_eval_internal, ipc_tt.c).
		 */
		if (kind == 0) {
			results[kind] = KERN_NOT_SUPPORTED;
			continue;
		}
		kr = kind == 1 ? task_read_for_pid(mach_task_self(), pid, &task) : task_inspect_for_pid(mach_task_self(), pid, &task);
		results[kind] = kr;
		if (kr == KERN_SUCCESS && task != MACH_PORT_NULL) {
			kr = task_threads(task, &threads, &count);
			results[kind] = kr == KERN_SUCCESS ? 0 : kr;
			if (kr == KERN_SUCCESS) {
				break;
			}
		}
	}
	if (kind == 3) {
		printf("net_test: sample %s[%d]: no way in: %s %d, %s %d, %s %d\n", comm, pid, kinds[0], results[0], kinds[1], results[1], kinds[2],
		    results[2]);
		return;
	}
	{
		/* EXP-0235 d: a task or thread suspended by RunningBoard shows as a nonzero suspend count -- the one guess that needs no registers */
		struct task_basic_info_64 tbi;
		mach_msg_type_number_t tbi_count = TASK_BASIC_INFO_64_COUNT;
		kern_return_t tkr = task_info(task, TASK_BASIC_INFO_64, (task_info_t)&tbi, &tbi_count);

		printf("net_test: sample %s[%d]: through %s, task_info %d, task suspend %d, %u threads\n", comm, pid, kinds[kind], tkr,
		    tkr == KERN_SUCCESS ? tbi.suspend_count : -1, count);
	}
	for (mach_msg_type_number_t t = 0; t < count; t++) {
		arm_thread_state64_t state;
		mach_msg_type_number_t state_count = ARM_THREAD_STATE64_COUNT;
		thread_basic_info_data_t basic;
		mach_msg_type_number_t basic_count = THREAD_BASIC_INFO_COUNT;
		uint64_t frames[14];
		unsigned n = 0;
		char line[1600];
		size_t used;
		uint64_t fp;

		kern_return_t skr, ikr;

		memset(&basic, 0, sizeof(basic));
		ikr = thread_info(threads[t], THREAD_BASIC_INFO, (thread_info_t)&basic, &basic_count);
		skr = thread_get_state(threads[t], ARM_THREAD_STATE64, (thread_state_t)&state, &state_count);
		if (skr != KERN_SUCCESS) {
			printf("net_test: sample %s[%d] thread %u: no registers (%d); info %d run %d suspend %d sleep %ds cpu %d%% flags %#x\n", comm, pid,
			    t, skr, ikr, basic.run_state, basic.suspend_count, basic.sleep_time, basic.cpu_usage / 10, basic.flags);
			mach_port_deallocate(mach_task_self(), threads[t]);
			continue;
		}
		frames[n++] = state.__pc;
		frames[n++] = state.__lr;
		fp = state.__fp;
		while (n < 14 && fp != 0 && (fp & 7) == 0) {
			uint64_t pair[2];
			vm_size_t got = 0;

			if (vm_read_overwrite(task, (vm_address_t)fp, sizeof(pair), (vm_address_t)pair, &got) != KERN_SUCCESS || got != sizeof(pair) ||
			    pair[1] == 0) {
				break;
			}
			frames[n++] = pair[1];
			if (pair[0] <= fp) {
				break;
			}
			fp = pair[0];
		}
		used = (size_t)snprintf(line, sizeof(line), "net_test: sample %s[%d] thread %u (state %d, suspend %d, sleep %ds, cpu %d%%):", comm, pid, t,
		    basic.run_state, basic.suspend_count, basic.sleep_time, basic.cpu_usage / 10);
		for (unsigned i = 0; i < n && used < sizeof(line) - 120; i++) {
			Dl_info info;

			if (dladdr((void *)frames[i], &info) && info.dli_sname != NULL && strcmp(info.dli_sname, "<redacted>") != 0) {
				const char *lib = info.dli_fname ? strrchr(info.dli_fname, '/') : NULL;

				used += (size_t)snprintf(line + used, sizeof(line) - used, " %s(%s)+%llu", info.dli_sname, lib ? lib + 1 : "?",
				    (unsigned long long)(frames[i] - (uint64_t)info.dli_saddr));
			} else if (info.dli_fbase != NULL) {
				/* EXP-0235 f: a redacted name as library + offset from its Mach-O header, for naming it offline from the dyld cache */
				const char *lib = info.dli_fname ? strrchr(info.dli_fname, '/') : NULL;

				used += (size_t)snprintf(line + used, sizeof(line) - used, " %s+%#llx", lib ? lib + 1 : "?",
				    (unsigned long long)(frames[i] - (uint64_t)info.dli_fbase));
			} else {
				used += (size_t)snprintf(line + used, sizeof(line) - used, " %#llx", (unsigned long long)frames[i]);
			}
		}
		printf("%s\n", line);
		mach_port_deallocate(mach_task_self(), threads[t]);
	}
	vm_deallocate(mach_task_self(), (vm_address_t)threads, count * sizeof(thread_t));
	mach_port_deallocate(mach_task_self(), task);
}

static void
samples_look(unsigned rounds, double interval)
{
	static const char *const needles[] = { "WebKi", "WebContent", "MobileSafari", "GPU", "Networking" };
	struct { pid_t pid; unsigned looked; } seen[64] = { { 0, 0 } };
	int safari_round = -1;

	for (unsigned round = 0; round < rounds; round++) {
		int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
		size_t size = 0;
		struct kinfo_proc *list;

		usleep((useconds_t)(interval * 1e6));
		if (sysctl(mib, 3, NULL, &size, NULL, 0) != 0 || (list = malloc(size)) == NULL) {
			continue;
		}
		if (sysctl(mib, 3, list, &size, NULL, 0) == 0) {
			for (size_t i = 0; i < size / sizeof(*list); i++) {
				const char *comm = list[i].kp_proc.p_comm;
				pid_t pid = list[i].kp_proc.p_pid;

				for (unsigned k = 0; k < sizeof(needles) / sizeof(needles[0]); k++) {
					unsigned slot;

					if (strstr(comm, needles[k]) == NULL) {
						continue;
					}
					if (safari_round < 0 && strstr(comm, "MobileSafari") != NULL) {
						safari_round = (int)round;
					}
					for (slot = 0; slot < 64 && seen[slot].pid != 0 && seen[slot].pid != pid; slot++) {
					}
					if (slot < 64 && seen[slot].looked < 3) {
						seen[slot].pid = pid;
						/* the first look is at once, the others a few rounds apart, so that a hang shows as the same place twice */
						if (seen[slot].looked == 0 || round % 3 == 0) {
							seen[slot].looked++;
							sample_one(pid, comm);
						}
					}
				}
			}
		}
		/* EXP-0235 f: about 60 s after Safari shows, every process once -- the one Safari waits on is somewhere among them */
		if (safari_round >= 0 && (int)round == safari_round + 4) {
			printf("net_test: sample all: begin\n");
			for (size_t i = 0; i < size / sizeof(*list); i++) {
				pid_t pid = list[i].kp_proc.p_pid;

				if (pid > 0 && pid != getpid()) {
					sample_one(pid, list[i].kp_proc.p_comm);
				}
			}
			printf("net_test: sample all: end\n");
		}
		free(list);
	}
}

/* ---- restartconfd ------------------------------------------------------------------------------------- */

/*
 * EXP-0220: configd starts about 160 s before the Mi 8's radio (en0) shows up, and does not make a network
 * service for an interface that comes later [guess]. This ends configd; launchd starts it again when anything
 * asks for it, and it reads the interfaces afresh. Only for finding out; the real fix is for the radio to be
 * there when configd starts, or for configd to be told.
 */
static void
restartconfd(void)
{
	int mib[4] = { CTL_KERN, KERN_PROC, KERN_PROC_ALL, 0 };
	size_t size = 0;
	struct kinfo_proc *list;
	int killed = 0;
	double start = seconds();

	while (if_nametoindex("en0") == 0 && seconds() - start < 400) {
		usleep(500000);
	}
	printf("net_test: restartconfd: en0 %s after %.1f s\n", if_nametoindex("en0") ? "is there" : "NOT there", seconds() - start);
	sleep(5);
	if (sysctl(mib, 3, NULL, &size, NULL, 0) != 0 || (list = malloc(size)) == NULL) {
		printf("net_test: restartconfd: no process list\n");
		return;
	}
	if (sysctl(mib, 3, list, &size, NULL, 0) == 0) {
		for (size_t i = 0; i < size / sizeof(*list); i++) {
			if (strcmp(list[i].kp_proc.p_comm, "configd") == 0 && kill(list[i].kp_proc.p_pid, SIGTERM) == 0) {
				printf("net_test: restartconfd: configd %d ended\n", list[i].kp_proc.p_pid);
				killed++;
			}
		}
	}
	free(list);
	if (killed == 0) {
		printf("net_test: restartconfd: no configd found\n");
	}
}

/* ---- watch ------------------------------------------------------------------------------------------ */

static double watch_start;

static void
watch_changed(SCDynamicStoreRef session, CFArrayRef keys, void *info)
{
	for (CFIndex i = 0; i < CFArrayGetCount(keys); i++) {
		NSString *key = (__bridge NSString *)CFArrayGetValueAtIndex(keys, i);
		id value = CFBridgingRelease(SCDynamicStoreCopyValue(session, (__bridge CFStringRef)key));
		NSString *names = [value isKindOfClass:NSDictionary.class] ?
		    [[[(NSDictionary *)value allKeys] sortedArrayUsingSelector:@selector(compare:)] componentsJoinedByString:@" "] : @"";

		printf("net_test: watch +%.2f s: %s %s%s%s\n", seconds() - watch_start, key.UTF8String, value ? "set" : "REMOVED",
		    value ? ": " : "", names.UTF8String);
	}
}

static void
watch(double limit)
{
	SCDynamicStoreRef session = SCDynamicStoreCreate(NULL, CFSTR("net_test watch"), (void *)watch_changed, NULL);
	NSArray *patterns = @[ @"State:/Network/Service/[^/]+/IPv4", @"State:/Network/Interface/en0/.*", @"State:/Network/Global/IPv4" ];
	CFRunLoopSourceRef source;

	if (session == NULL || !SCDynamicStoreSetNotificationKeys(session, NULL, (__bridge CFArrayRef)patterns) ||
	    (source = SCDynamicStoreCreateRunLoopSource(NULL, session, 0)) == NULL) {
		printf("net_test: watch: no session with configd\n");
		return;
	}
	watch_start = seconds();
	printf("net_test: watch: for %.0f s\n", limit);
	CFRunLoopAddSource(CFRunLoopGetCurrent(), source, kCFRunLoopDefaultMode);
	CFRunLoopRunInMode(kCFRunLoopDefaultMode, limit, false);
	CFRunLoopRemoveSource(CFRunLoopGetCurrent(), source, kCFRunLoopDefaultMode);
	CFRelease(source);
	CFRelease(session);
}

/* ---- wrongjoin --------------------------------------------------------------------------------------- */

struct apple80211req {
	char name[16];
	int32_t type, value;
	uint32_t length;
	void *data __attribute__((aligned(8)));
};

#define SIOCSA80211     0x802869c8u
#define SIOCGA80211     0xc02869c9u

static void
wrongjoin(void)
{
	static const char wrong[] = "not-the-passphrase-0";     /* (a passphrase nobody has: the test is that it fails) */
	uint8_t ssid[32], assoc[592];
	struct apple80211req request = { .name = "en0" };
	int s = socket(AF_INET, SOCK_DGRAM, 0);
	double start;
	uint32_t length;

	request.type = 1;
	request.length = sizeof(ssid);
	request.data = ssid;
	if (s < 0 || ioctl(s, SIOCGA80211, &request) != 0 || request.length == 0 || request.length > sizeof(ssid)) {
		printf("net_test: wrongjoin: no network is joined (or no radio): nothing to try\n");
		if (s >= 0) {
			close(s);
		}
		return;
	}
	length = request.length;
	/* the layout of iOS 16.5 (bsd/dev/redwood_apple80211.c of the kernel): version, mode, authentication lower and
	 * upper, the name's length and the name, the access point (none: any), the key's version, length and kind (10:
	 * a passphrase as typed), the key */
	memset(assoc, 0, sizeof(assoc));
	*(uint32_t *)(assoc + 0x00) = 1;
	*(uint16_t *)(assoc + 0x04) = 1;
	*(uint16_t *)(assoc + 0x06) = 1;
	*(uint16_t *)(assoc + 0x08) = 8;
	*(uint32_t *)(assoc + 0x0c) = length;
	memcpy(assoc + 0x10, ssid, length);
	*(uint32_t *)(assoc + 0x38) = 1;
	*(uint32_t *)(assoc + 0x3c) = sizeof(wrong) - 1;
	*(uint32_t *)(assoc + 0x40) = 10;
	memcpy(assoc + 0x48, wrong, sizeof(wrong) - 1);
	memset(&request, 0, sizeof(request));
	strlcpy(request.name, "en0", sizeof(request.name));
	request.type = 20;
	request.length = sizeof(assoc);
	request.data = assoc;
	start = seconds();
	if (ioctl(s, SIOCSA80211, &request) != 0) {
		printf("net_test: wrongjoin: the kernel refuses the request: %s\n", strerror(errno));
		close(s);
		return;
	}
	printf("net_test: wrongjoin: a join with a wrong passphrase is asked for (a name of %u bytes)\n", length);
	for (;;) {
		memset(&request, 0, sizeof(request));
		strlcpy(request.name, "en0", sizeof(request.name));
		request.type = 21;
		if (ioctl(s, SIOCGA80211, &request) != 0) {
			printf("net_test: wrongjoin: the result cannot be asked for: %s\n", strerror(errno));
			break;
		}
		if (request.value != 0 || seconds() - start > 60) {
			printf("net_test: wrongjoin: the result is %d after %.1f s%s\n", request.value, seconds() - start, request.value == 21 ?
			    " (Apple80211's \"invalid PMK\": a wrong passphrase)" : request.value == 0 ? " (NOT OVER)" : "");
			break;
		}
		usleep(200000);
	}
	close(s);
}

int
main(int argc, char **argv)
{
	setvbuf(stdout, NULL, _IOLBF, 0);      /* the console is not a terminal: without this the lines wait for the process to end */
	setvbuf(stdout, NULL, _IOLBF, 0);
	@autoreleasepool {
		for (int i = 1; i < argc; i++) {
			const char *step = argv[i];

			if (strcmp(step, "show") == 0) {
				show(NULL, false);
			} else if (strcmp(step, "store") == 0) {
				store(i + 1 < argc && strchr(argv[i + 1], ':') != NULL ? argv[++i] : NULL);
			} else if (strcmp(step, "dhcp") == 0 && i + 1 < argc) {
				dhcp(argv[++i]);
			} else if (strcmp(step, "waitaddr") == 0 && i + 2 < argc) {
				const char *interface = argv[++i];
				double start = seconds(), limit = atof(argv[++i]);

				while (!show(interface, true) && seconds() - start < limit) {
					usleep(250000);
				}
				printf("net_test: waitaddr %s: %s after %.1f s\n", interface, show(interface, true) ? "an address" :
				    "NO address", seconds() - start);
				show(interface, false);
			} else if (strcmp(step, "resolve") == 0 && i + 1 < argc) {
				resolve(argv[++i], NULL, 0);
			} else if (strcmp(step, "tcp") == 0 && i + 2 < argc) {
				tcp(argv[i + 1], argv[i + 2]);
				i += 2;
			} else if (strcmp(step, "fetch") == 0 && i + 1 < argc) {
				fetch(argv[++i]);
			} else if (strcmp(step, "reach") == 0 && i + 1 < argc) {
				reach(argv[++i]);
			} else if (strcmp(step, "wait") == 0 && i + 1 < argc) {
				usleep((useconds_t)(atof(argv[++i]) * 1e6));
			} else if (strcmp(step, "wifi") == 0) {
				wifi();
			} else if (strcmp(step, "samples") == 0 && i + 2 < argc) {
				unsigned rounds = (unsigned)atoi(argv[++i]);

				samples_look(rounds, atof(argv[++i]));
			} else if (strcmp(step, "gestalt") == 0) {
				gestalt_look();
			} else if (strcmp(step, "kev") == 0 && i + 1 < argc) {
				kev_look(atof(argv[++i]));
			} else if (strcmp(step, "path") == 0 && i + 1 < argc) {
				path_look(atof(argv[++i]));
			} else if (strcmp(step, "restartconfd") == 0) {
				restartconfd();
			} else if (strcmp(step, "watch") == 0 && i + 1 < argc) {
				watch(atof(argv[++i]));
			} else if (strcmp(step, "wrongjoin") == 0) {
				wrongjoin();
			} else {
				fprintf(stderr, "net_test: bad step \"%s\"\n", step);
				return 1;
			}
		}
	}
	return 0;
}
