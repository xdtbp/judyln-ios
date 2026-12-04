/*
 * vk_submit: the smallest thing Turnip can be asked to actually do, and then prove it did it.
 *
 * vk_probe stopped at "a device can be created", which touches no memory and submits no work. This one
 * goes one step further and no more: one 64x64 colour image, cleared to a known colour, copied to a
 * host-visible buffer, read back and compared. There is no shader, no pipeline and no render pass --
 * just allocation, a command buffer, one submit and one fence.
 *
 * It is deliberately built this way because every one of those is unproven on this kernel:
 *   - an image in device-local memory exercises GEM allocation and the GPU address path (GET_IOVA),
 *   - the submit exercises MSM_SUBMIT and the ring, and the fence exercises MSM_WAIT_FENCE,
 *   - the read back exercises clientMemoryForType / IOConnectMapMemory64.
 * A failure at any of them names itself, which is the point.
 *
 * TU_DEBUG=sysmem: the kernel does not program UCHE_GMEM_RANGE_MIN/MAX yet (it never needed to; the GL
 * path has always been sysmem), so Turnip is told to keep every resource in system memory.
 *
 * It waits 20 s before touching the ring, so a hang here leaves a booted, logged system behind it.
 */
#include <dlfcn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>

#define SIDE 64
#define PIXELS (SIDE * SIDE)
#define BYTES (PIXELS * 4)
#define WAIT_MS 3000

static void *gLib;
static PFN_vkGetInstanceProcAddr gGetProcAddr;

static PFN_vkVoidFunction
sym_at(VkInstance instance, const char *name)
{
	PFN_vkVoidFunction p;

	if (gGetProcAddr == NULL) {
		printf("vk_submit: the driver exports no vkGetInstanceProcAddr\n");
		return NULL;
	}
	p = gGetProcAddr(instance, name);
	if (p == NULL) {
		printf("vk_submit: %s: the driver returns nothing for it\n", name);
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
	case VK_ERROR_MEMORY_MAP_FAILED: return "VK_ERROR_MEMORY_MAP_FAILED";
	case VK_ERROR_EXTENSION_NOT_PRESENT: return "VK_ERROR_EXTENSION_NOT_PRESENT";
	case VK_ERROR_FEATURE_NOT_PRESENT: return "VK_ERROR_FEATURE_NOT_PRESENT";
	case VK_ERROR_FORMAT_NOT_SUPPORTED: return "VK_ERROR_FORMAT_NOT_SUPPORTED";
	case VK_ERROR_INCOMPATIBLE_DRIVER: return "VK_ERROR_INCOMPATIBLE_DRIVER";
	default: return "some other VkResult";
	}
}

#define CHECK(label, call)                                                                                             \
	do {                                                                                                           \
		VkResult r_ = (call);                                                                                   \
		printf("vk_submit: %-34s -> %s\n", label, result_name(r_));                                             \
		if (r_ != VK_SUCCESS) {                                                                                 \
			printf("vk_submit: stopped at %s\n", label);                                                    \
			return 1;                                                                                       \
		}                                                                                                      \
	} while (0)

int
main(void)
{
	PFN_vkCreateInstance create_instance;
	PFN_vkEnumerateInstanceVersion enumerate_version;
	PFN_vkEnumeratePhysicalDevices enumerate_devices;
	PFN_vkGetPhysicalDeviceMemoryProperties get_memory_properties;
	PFN_vkGetPhysicalDeviceQueueFamilyProperties get_families;
	PFN_vkCreateDevice create_device;
	PFN_vkGetDeviceQueue get_queue;
	PFN_vkDeviceWaitIdle device_wait_idle;
	PFN_vkCreateImage create_image;
	PFN_vkGetImageMemoryRequirements image_requirements;
	PFN_vkCreateBuffer create_buffer;
	PFN_vkGetBufferMemoryRequirements buffer_requirements;
	PFN_vkAllocateMemory allocate_memory;
	PFN_vkBindImageMemory bind_image;
	PFN_vkBindBufferMemory bind_buffer;
	PFN_vkCreateCommandPool create_pool;
	PFN_vkAllocateCommandBuffers alloc_commands;
	PFN_vkBeginCommandBuffer begin_commands;
	PFN_vkCmdClearColorImage clear_image;
	PFN_vkCmdPipelineBarrier barrier;
	PFN_vkCmdCopyImageToBuffer copy_to_buffer;
	PFN_vkEndCommandBuffer end_commands;
	PFN_vkCreateFence create_fence;
	PFN_vkQueueSubmit queue_submit;
	PFN_vkWaitForFences wait_fences;
	PFN_vkMapMemory map_memory;
	PFN_vkUnmapMemory unmap_memory;

	VkInstance instance = VK_NULL_HANDLE;
	VkPhysicalDevice physical = VK_NULL_HANDLE;
	VkDevice device = VK_NULL_HANDLE;
	VkQueue queue = VK_NULL_HANDLE;
	VkImage image = VK_NULL_HANDLE;
	VkDeviceMemory image_memory = VK_NULL_HANDLE;
	VkBuffer buffer = VK_NULL_HANDLE;
	VkDeviceMemory buffer_memory = VK_NULL_HANDLE;
	VkCommandPool pool = VK_NULL_HANDLE;
	VkCommandBuffer commands = VK_NULL_HANDLE;
	VkFence fence = VK_NULL_HANDLE;
	VkPhysicalDevice dev_props_memory[1];
	VkPhysicalDeviceMemoryProperties memory_properties;
	VkPhysicalDevice devices[4];
	uint32_t count = 4, families = 0, pick = 0, i, api = 0;
	VkResult r;
	float priority = 1.0f;

	(void)dev_props_memory;

	/* Ask for the sysmem path before the driver is even loaded: it reads this when it makes the device. */
	setenv("TU_DEBUG", "sysmem", 1);

	/* The rest of the boot happens while we wait: a hang here must not be the first thing on screen. */
	printf("vk_submit: waiting 20 s before touching the ring\n");
	fflush(stdout);
	sleep(20);

	gLib = dlopen("/redwood/lib/libvulkan_freedreno.dylib", RTLD_NOW | RTLD_LOCAL);
	if (gLib == NULL) {
		printf("vk_submit: dlopen failed: %s\n", dlerror());
		return 1;
	}
	printf("vk_submit: libvulkan_freedreno opened\n");
	fflush(stdout);

	gGetProcAddr = (PFN_vkGetInstanceProcAddr)dlsym(gLib, "vkGetInstanceProcAddr");
	if (gGetProcAddr == NULL) {
		printf("vk_submit: the library has no vkGetInstanceProcAddr\n");
		return 1;
	}

	create_instance = (PFN_vkCreateInstance)sym("vkCreateInstance");
	enumerate_version = (PFN_vkEnumerateInstanceVersion)sym("vkEnumerateInstanceVersion");
	if (create_instance == NULL) {
		return 1;
	}
	if (enumerate_version != NULL) {
		enumerate_version(&api);
		printf("vk_submit: the driver speaks Vulkan %u.%u.%u\n", VK_API_VERSION_MAJOR(api), VK_API_VERSION_MINOR(api),
		    VK_API_VERSION_PATCH(api));
	}

	{
		VkApplicationInfo app = {
			.sType = VK_STRUCTURE_TYPE_APPLICATION_INFO,
			.pApplicationName = "vk_submit",
			.applicationVersion = 1,
			.pEngineName = "none",
			.engineVersion = 1,
			.apiVersion = VK_API_VERSION_1_0,
		};
		VkInstanceCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO,
			.pApplicationInfo = &app,
		};

		CHECK("vkCreateInstance", create_instance(&info, NULL, &instance));
	}

	enumerate_devices = (PFN_vkEnumeratePhysicalDevices)sym_at(instance, "vkEnumeratePhysicalDevices");
	get_memory_properties = (PFN_vkGetPhysicalDeviceMemoryProperties)sym_at(instance, "vkGetPhysicalDeviceMemoryProperties");
	get_families = (PFN_vkGetPhysicalDeviceQueueFamilyProperties)sym_at(instance, "vkGetPhysicalDeviceQueueFamilyProperties");
	create_device = (PFN_vkCreateDevice)sym_at(instance, "vkCreateDevice");
	get_queue = (PFN_vkGetDeviceQueue)sym_at(instance, "vkGetDeviceQueue");
	device_wait_idle = (PFN_vkDeviceWaitIdle)sym_at(instance, "vkDeviceWaitIdle");
	create_image = (PFN_vkCreateImage)sym_at(instance, "vkCreateImage");
	image_requirements = (PFN_vkGetImageMemoryRequirements)sym_at(instance, "vkGetImageMemoryRequirements");
	create_buffer = (PFN_vkCreateBuffer)sym_at(instance, "vkCreateBuffer");
	buffer_requirements = (PFN_vkGetBufferMemoryRequirements)sym_at(instance, "vkGetBufferMemoryRequirements");
	allocate_memory = (PFN_vkAllocateMemory)sym_at(instance, "vkAllocateMemory");
	bind_image = (PFN_vkBindImageMemory)sym_at(instance, "vkBindImageMemory");
	bind_buffer = (PFN_vkBindBufferMemory)sym_at(instance, "vkBindBufferMemory");
	create_pool = (PFN_vkCreateCommandPool)sym_at(instance, "vkCreateCommandPool");
	alloc_commands = (PFN_vkAllocateCommandBuffers)sym_at(instance, "vkAllocateCommandBuffers");
	begin_commands = (PFN_vkBeginCommandBuffer)sym_at(instance, "vkBeginCommandBuffer");
	clear_image = (PFN_vkCmdClearColorImage)sym_at(instance, "vkCmdClearColorImage");
	barrier = (PFN_vkCmdPipelineBarrier)sym_at(instance, "vkCmdPipelineBarrier");
	copy_to_buffer = (PFN_vkCmdCopyImageToBuffer)sym_at(instance, "vkCmdCopyImageToBuffer");
	end_commands = (PFN_vkEndCommandBuffer)sym_at(instance, "vkEndCommandBuffer");
	create_fence = (PFN_vkCreateFence)sym_at(instance, "vkCreateFence");
	queue_submit = (PFN_vkQueueSubmit)sym_at(instance, "vkQueueSubmit");
	wait_fences = (PFN_vkWaitForFences)sym_at(instance, "vkWaitForFences");
	map_memory = (PFN_vkMapMemory)sym_at(instance, "vkMapMemory");
	unmap_memory = (PFN_vkUnmapMemory)sym_at(instance, "vkUnmapMemory");
	if (enumerate_devices == NULL || get_memory_properties == NULL || get_families == NULL || create_device == NULL ||
	    get_queue == NULL || create_image == NULL || image_requirements == NULL || create_buffer == NULL ||
	    buffer_requirements == NULL || allocate_memory == NULL || bind_image == NULL || bind_buffer == NULL ||
	    create_pool == NULL || alloc_commands == NULL || begin_commands == NULL || clear_image == NULL ||
	    barrier == NULL || copy_to_buffer == NULL || end_commands == NULL || create_fence == NULL ||
	    queue_submit == NULL || wait_fences == NULL || map_memory == NULL) {
		printf("vk_submit: the driver is missing an entry point\n");
		return 1;
	}

	CHECK("vkEnumeratePhysicalDevices", enumerate_devices(instance, &count, devices));
	if (count == 0) {
		printf("vk_submit: no device\n");
		return 1;
	}
	physical = devices[0];

	get_memory_properties(physical, &memory_properties);
	get_families(physical, &families, NULL);
	{
		VkQueueFamilyProperties *list = calloc(families ? families : 1, sizeof(*list));

		if (list == NULL) {
			return 1;
		}
		get_families(physical, &families, list);
		for (i = 0; i < families; i++) {
			if ((list[i].queueFlags & VK_QUEUE_GRAPHICS_BIT) && list[i].queueCount != 0) {
				pick = i;
			}
		}
		free(list);
	}

	{
		float prio = priority;
		VkDeviceQueueCreateInfo queue_info = {
			.sType = VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO,
			.queueFamilyIndex = pick,
			.queueCount = 1,
			.pQueuePriorities = &prio,
		};
		VkDeviceCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO,
			.queueCreateInfoCount = 1,
			.pQueueCreateInfos = &queue_info,
		};

		CHECK("vkCreateDevice", create_device(physical, &info, NULL, &device));
	}
	get_queue(device, pick, 0, &queue);

	/* ---- the image the GPU will clear ------------------------------------------------------- */
	{
		VkImageCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO,
			.imageType = VK_IMAGE_TYPE_2D,
			.format = VK_FORMAT_R8G8B8A8_UNORM,
			.extent = { SIDE, SIDE, 1 },
			.mipLevels = 1,
			.arrayLayers = 1,
			.samples = VK_SAMPLE_COUNT_1_BIT,
			.tiling = VK_IMAGE_TILING_OPTIMAL,
			.usage = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT,
			.sharingMode = VK_SHARING_MODE_EXCLUSIVE,
			.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED,
		};
		VkMemoryRequirements needs;
		VkMemoryAllocateInfo alloc;

		CHECK("vkCreateImage", create_image(device, &info, NULL, &image));
		image_requirements(device, image, &needs);
		printf("vk_submit: image needs %llu bytes, type bits %#x\n", (unsigned long long)needs.size, needs.memoryTypeBits);
		alloc = (VkMemoryAllocateInfo){
			.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
			.allocationSize = needs.size,
			.memoryTypeIndex = 0,
		};
		for (i = 0; i < memory_properties.memoryTypeCount; i++) {
			if ((needs.memoryTypeBits & (1u << i)) && (memory_properties.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT)) {
				alloc.memoryTypeIndex = i;
				break;
			}
		}
		printf("vk_submit: image memory type %u of %u\n", alloc.memoryTypeIndex, memory_properties.memoryTypeCount);
		CHECK("vkAllocateMemory (image)", allocate_memory(device, &alloc, NULL, &image_memory));
		CHECK("vkBindImageMemory", bind_image(device, image, image_memory, 0));
	}

	/* ---- where the pixels come back to ------------------------------------------------------ */
	{
		VkBufferCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO,
			.size = BYTES,
			.usage = VK_BUFFER_USAGE_TRANSFER_DST_BIT,
			.sharingMode = VK_SHARING_MODE_EXCLUSIVE,
		};
		VkMemoryRequirements needs;
		VkMemoryAllocateInfo alloc;

		CHECK("vkCreateBuffer", create_buffer(device, &info, NULL, &buffer));
		buffer_requirements(device, buffer, &needs);
		alloc = (VkMemoryAllocateInfo){
			.sType = VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO,
			.allocationSize = needs.size,
			.memoryTypeIndex = 0,
		};
		for (i = 0; i < memory_properties.memoryTypeCount; i++) {
			if ((needs.memoryTypeBits & (1u << i)) &&
			    (memory_properties.memoryTypes[i].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT)) {
				alloc.memoryTypeIndex = i;
				break;
			}
		}
		printf("vk_submit: buffer memory type %u (host visible: %s)\n", alloc.memoryTypeIndex,
		    (memory_properties.memoryTypes[alloc.memoryTypeIndex].propertyFlags & VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT) ? "yes" : "no");
		CHECK("vkAllocateMemory (buffer)", allocate_memory(device, &alloc, NULL, &buffer_memory));
		CHECK("vkBindBufferMemory", bind_buffer(device, buffer, buffer_memory, 0));
	}

	/* ---- one command buffer: clear, then copy out ------------------------------------------- */
	{
		VkCommandPoolCreateInfo info = {
			.sType = VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO,
			.queueFamilyIndex = pick,
		};
		VkCommandBufferAllocateInfo alloc = {
			.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO,
			.commandBufferCount = 1,
			.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY,
		};
		VkCommandBufferBeginInfo begin = {
			.sType = VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO,
			.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT,
		};

		CHECK("vkCreateCommandPool", create_pool(device, &info, NULL, &pool));
		alloc.commandPool = pool;
		CHECK("vkAllocateCommandBuffers", alloc_commands(device, &alloc, &commands));
		CHECK("vkBeginCommandBuffer", begin_commands(commands, &begin));

		{
			VkImageMemoryBarrier to_clear = {
				.sType = VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER,
				.srcAccessMask = 0,
				.dstAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT,
				.oldLayout = VK_IMAGE_LAYOUT_UNDEFINED,
				.newLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
				.srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
				.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
				.image = image,
				.subresourceRange = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1 },
			};
			VkClearColorValue colour = { { 0.25f, 0.5f, 0.75f, 1.0f } };
			VkImageSubresourceRange range = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1 };
			VkImageMemoryBarrier to_copy = to_clear;
			VkBufferImageCopy region = {
				.bufferOffset = 0,
				.bufferRowLength = 0,
				.bufferImageHeight = 0,
				.imageSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
				.imageOffset = { 0, 0, 0 },
				.imageExtent = { SIDE, SIDE, 1 },
			};

			barrier(commands, VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1,
			    &to_clear);
			clear_image(commands, image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &colour, 1, &range);
			to_copy.srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT;
			to_copy.dstAccessMask = VK_ACCESS_TRANSFER_READ_BIT;
			to_copy.oldLayout = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
			to_copy.newLayout = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
			barrier(commands, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_TRANSFER_BIT, 0, 0, NULL, 0, NULL, 1,
			    &to_copy);
			copy_to_buffer(commands, image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, buffer, 1, &region);
		}
		CHECK("vkEndCommandBuffer", end_commands(commands));
	}

	/* ---- submit, and wait no longer than WAIT_MS -------------------------------------------- */
	{
		VkFenceCreateInfo info = { .sType = VK_STRUCTURE_TYPE_FENCE_CREATE_INFO };
		VkSubmitInfo submit = {
			.sType = VK_STRUCTURE_TYPE_SUBMIT_INFO,
			.commandBufferCount = 1,
			.pCommandBuffers = &commands,
		};

		CHECK("vkCreateFence", create_fence(device, &info, NULL, &fence));
		printf("vk_submit: submitting one clear + copy ...\n");
		fflush(stdout);
		CHECK("vkQueueSubmit", queue_submit(queue, 1, &submit, fence));
		r = wait_fences(device, 1, &fence, VK_TRUE, WAIT_MS);
		printf("vk_submit: vkWaitForFences(%d ms) -> %s\n", WAIT_MS, result_name(r));
		if (r != VK_SUCCESS) {
			printf("vk_submit: the GPU did not finish the work in time\n");
			return 1;
		}
	}

	/* ---- read the pixels back --------------------------------------------------------------- */
	{
		void *mapped = NULL;

		CHECK("vkMapMemory", map_memory(device, buffer_memory, 0, VK_WHOLE_SIZE, 0, &mapped));
		{
			const unsigned char *p = mapped;
			unsigned x = 0;

			printf("vk_submit: first pixel %02x %02x %02x %02x (expect 40 80 bf ff)\n", p[0], p[1], p[2], p[3]);
			for (i = 0; i < BYTES; i += 4) {
				if (p[i] != 0x40 || p[i + 1] != 0x80 || p[i + 2] != 0xbf || p[i + 3] != 0xff) {
					x++;
				}
			}
			printf("vk_submit: %u of %u pixels differ from the colour that was cleared\n", x, (unsigned)PIXELS);
			printf("vk_submit: %s\n", x == 0 ? "THE GPU DREW IT: clear reached system memory and came back"
							 : "the pixels are not what was cleared");
		}
		if (unmap_memory != NULL) {
			unmap_memory(device, buffer_memory);
		}
	}

	if (device_wait_idle != NULL) {
		device_wait_idle(device);
	}
	printf("vk_submit: done\n");
	return 0;
}
