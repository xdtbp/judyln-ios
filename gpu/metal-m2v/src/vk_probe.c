/*
 * vk_probe: ask Turnip (libvulkan_freedreno) what it makes of this phone's GPU, without drawing anything.
 *
 * It opens /redwood/lib/libvulkan_freedreno.dylib by its vkGetInstanceProcAddr (there is no Vulkan loader
 * here), creates an instance, lists the physical devices with their properties, creates one device with a
 * graphics queue, then gives it all back. No command buffer is submitted and no memory is allocated, so a
 * GPU that cannot do what Turnip expects is reported by a Vulkan error rather than by a hang.
 *
 * One Vulkan rule matters here: vkGetInstanceProcAddr(NULL, name) only has to answer the *global*
 * commands (vkCreateInstance, vkEnumerateInstanceVersion, ...). Instance-level commands
 * (vkEnumeratePhysicalDevices and everything below it) are only valid when asked for with the instance
 * handle, so they are looked up after the instance exists. The first version of this probe asked for
 * them with NULL and reported "the driver does not export it" for all of them -- which said nothing
 * about Turnip and everything about this file.
 *
 * Built into the image beside the other tests; /redwood/etc/rc.jobs runs it once at boot.
 */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>

static void *gLib;
static PFN_vkGetInstanceProcAddr gGetProcAddr;

static PFN_vkVoidFunction
sym_at(VkInstance instance, const char *name)
{
	PFN_vkVoidFunction p;

	if (gGetProcAddr == NULL) {
		printf("vk_probe: the driver exports no vkGetInstanceProcAddr\n");
		return NULL;
	}
	p = gGetProcAddr(instance, name);
	if (p == NULL) {
		printf("vk_probe: %s: the driver returns nothing for it%s\n", name, instance == VK_NULL_HANDLE ? " (asked without an instance)" : "");
	}
	return p;
}

static PFN_vkVoidFunction
sym(const char *name)
{
	return sym_at(VK_NULL_HANDLE, name);
}

static const char *
result_name(VkResult r)
{
	switch (r) {
	case VK_SUCCESS: return "VK_SUCCESS";
	case VK_NOT_READY: return "VK_NOT_READY";
	case VK_TIMEOUT: return "VK_TIMEOUT";
	case VK_ERROR_OUT_OF_HOST_MEMORY: return "VK_ERROR_OUT_OF_HOST_MEMORY";
	case VK_ERROR_OUT_OF_DEVICE_MEMORY: return "VK_ERROR_OUT_OF_DEVICE_MEMORY";
	case VK_ERROR_INITIALIZATION_FAILED: return "VK_ERROR_INITIALIZATION_FAILED";
	case VK_ERROR_DEVICE_LOST: return "VK_ERROR_DEVICE_LOST";
	case VK_ERROR_EXTENSION_NOT_PRESENT: return "VK_ERROR_EXTENSION_NOT_PRESENT";
	case VK_ERROR_FEATURE_NOT_PRESENT: return "VK_ERROR_FEATURE_NOT_PRESENT";
	case VK_ERROR_INCOMPATIBLE_DRIVER: return "VK_ERROR_INCOMPATIBLE_DRIVER";
	default: return "some other VkResult";
	}
}

int
main(void)
{
	PFN_vkCreateInstance create_instance;
	PFN_vkEnumerateInstanceVersion enumerate_version;
	PFN_vkEnumeratePhysicalDevices enumerate_devices;
	PFN_vkGetPhysicalDeviceProperties get_properties;
	PFN_vkGetPhysicalDeviceQueueFamilyProperties get_families;
	PFN_vkCreateDevice create_device;
	PFN_vkDestroyDevice destroy_device;
	PFN_vkDestroyInstance destroy_instance;
	VkInstance instance = VK_NULL_HANDLE;
	VkPhysicalDevice devices[8];
	uint32_t count = 8, families = 0, api = 0;
	VkResult r;
	float priority = 1.0f;

	gLib = dlopen("/redwood/lib/libvulkan_freedreno.dylib", RTLD_NOW | RTLD_LOCAL);
	if (gLib == NULL) {
		printf("vk_probe: dlopen failed: %s\n", dlerror());
		return 1;
	}
	printf("vk_probe: libvulkan_freedreno opened\n");

	gGetProcAddr = (PFN_vkGetInstanceProcAddr)dlsym(gLib, "vkGetInstanceProcAddr");
	if (gGetProcAddr == NULL) {
		printf("vk_probe: the library has no vkGetInstanceProcAddr\n");
		return 1;
	}

	/* the two global commands, which must be answerable without an instance */
	create_instance = (PFN_vkCreateInstance)sym("vkCreateInstance");
	enumerate_version = (PFN_vkEnumerateInstanceVersion)sym("vkEnumerateInstanceVersion");
	if (create_instance == NULL) {
		printf("vk_probe: the driver cannot even make an instance\n");
		return 1;
	}
	if (enumerate_version != NULL) {
		enumerate_version(&api);
		printf("vk_probe: the driver speaks Vulkan %u.%u.%u\n", VK_API_VERSION_MAJOR(api), VK_API_VERSION_MINOR(api),
		    VK_API_VERSION_PATCH(api));
	}

	{
		VkApplicationInfo app = {
			.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
			.pApplicationName = "vk_probe",
			.applicationVersion = 1,
			.pEngineName = "none",
			.engineVersion = 1,
			.apiVersion = VK_API_VERSION_1_0,
		};
		VkInstanceCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
			.pApplicationInfo = &app,
		};

		r = create_instance(&info, NULL, &instance);
		printf("vk_probe: vkCreateInstance -> %s\n", result_name(r));
		if (r != VK_SUCCESS) {
			return 1;
		}
	}

	/* everything from here down is instance-level: ask with the handle we just got */
	enumerate_devices = (PFN_vkEnumeratePhysicalDevices)sym_at(instance, "vkEnumeratePhysicalDevices");
	get_properties = (PFN_vkGetPhysicalDeviceProperties)sym_at(instance, "vkGetPhysicalDeviceProperties");
	get_families = (PFN_vkGetPhysicalDeviceQueueFamilyProperties)sym_at(instance, "vkGetPhysicalDeviceQueueFamilyProperties");
	create_device = (PFN_vkCreateDevice)sym_at(instance, "vkCreateDevice");
	destroy_device = (PFN_vkDestroyDevice)sym_at(instance, "vkDestroyDevice");
	destroy_instance = (PFN_vkDestroyInstance)sym_at(instance, "vkDestroyInstance");
	if (enumerate_devices == NULL || get_properties == NULL || get_families == NULL || create_device == NULL) {
		printf("vk_probe: the driver is missing an entry point\n");
		if (destroy_instance != NULL) {
			destroy_instance(instance, NULL);
		}
		return 1;
	}

	r = enumerate_devices(instance, &count, count ? devices : NULL);
	printf("vk_probe: vkEnumeratePhysicalDevices -> %s, %u device(s)\n", result_name(r), count);
	if (r != VK_SUCCESS || count == 0) {
		if (destroy_instance != NULL) {
			destroy_instance(instance, NULL);
		}
		return 1;
	}

	{
		VkPhysicalDeviceProperties props;

		memset(&props, 0, sizeof(props));
		get_properties(devices[0], &props);
		printf("vk_probe: device '%s', API %u.%u.%u, type %u\n", props.deviceName,
		    VK_API_VERSION_MAJOR(props.apiVersion), VK_API_VERSION_MINOR(props.apiVersion),
		    VK_API_VERSION_PATCH(props.apiVersion), props.deviceType);
	}

	families = 0;
	get_families(devices[0], &families, NULL);
	printf("vk_probe: %u queue family(ies)\n", families);

	{
		VkQueueFamilyProperties *list = calloc(families ? families : 1, sizeof(*list));
		uint32_t pick = 0, i;

		if (list == NULL) {
			return 1;
		}
		get_families(devices[0], &families, list);
		for (i = 0; i < families; i++) {
			printf("vk_probe:   family %u: %u queue(s), flags %#x\n", i, list[i].queueCount, list[i].queueFlags);
			if ((list[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) && list[i].queueCount != 0) {
				pick = i;
			}
		}

		{
			float prio = priority;
			VkDeviceQueueCreateInfo queue = {
				.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
				.queueFamilyIndex = pick,
				.queueCount = 1,
				.pQueuePriorities = &prio,
			};
			VkDeviceCreateInfo info = {
				.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
				.queueCreateInfoCount = 1,
				.pQueueCreateInfos = &queue,
			};
			VkDevice device = VK_NULL_HANDLE;

			r = create_device(devices[0], &info, NULL, &device);
			printf("vk_probe: vkCreateDevice -> %s\n", result_name(r));
			if (r == VK_SUCCESS) {
				printf("vk_probe: THE GPU ANSWERS: device created, nothing submitted\n");
				if (destroy_device != NULL) {
					destroy_device(device, NULL);
				}
			}
		}
		free(list);
	}

	if (destroy_instance != NULL) {
		destroy_instance(instance, NULL);
	}
	printf("vk_probe: done\n");
	return 0;
}
