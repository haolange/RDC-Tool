// Headless multi-pass Vulkan frame with a known structure, used to record the multipass_*.rdc fixtures.
// Usage: multipass --variant <name> --shaders <spirv dir> (--validate | --capture <path template>)
#include <dlfcn.h>
#include <vulkan/vulkan.h>

#include <array>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <functional>
#include <string>
#include <vector>

#include "renderdoc_app.h"

namespace {

constexpr uint32_t kSize = 256;
constexpr uint32_t kBloomMips = 4;
constexpr uint32_t kTextureSize = 32;
constexpr uint32_t kLightCount = 8;
constexpr int kCapturedFrame = 3;
constexpr VkFormat kHdrFormat = VK_FORMAT_R16G16B16A16_SFLOAT;
constexpr VkFormat kLdrFormat = VK_FORMAT_R8G8B8A8_UNORM;
constexpr VkFormat kDepthFormat = VK_FORMAT_D32_SFLOAT;
constexpr VkImageLayout kSampled = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
constexpr VkImageLayout kDepthRead = VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL;

#define CHECK(call)                                                                  \
    do {                                                                             \
        VkResult result_ = (call);                                                   \
        if (result_ != VK_SUCCESS) fail(std::string(#call) + " returned " + std::to_string(result_)); \
    } while (0)

[[noreturn]] void fail(const std::string& message) {
    std::fprintf(stderr, "multipass: %s\n", message.c_str());
    std::exit(1);
}

// Host-side differences between variants. The nan and overdraw defects live in shaders instead: run.sh builds
// those variants' SPIR-V into separate directories, so this program records them exactly like good.
struct Variant {
    bool wrongTexture = false, wrongBlend = false, redundantPass = false, labels = true;
};

Variant parseVariant(const std::string& name) {
    Variant v;
    if (name == "wrong_texture") v.wrongTexture = true;
    else if (name == "wrong_blend") v.wrongBlend = true;
    else if (name == "redundant_pass") v.redundantPass = true;
    else if (name == "no_labels") v.labels = false;
    else if (name != "good" && name != "nan" && name != "overdraw") fail("unknown variant " + name);
    return v;
}

// Column-major 4x4 matrix, as GLSL expects it.
using Mat4 = std::array<float, 16>;

Mat4 multiply(const Mat4& a, const Mat4& b) {
    Mat4 out{};
    for (int col = 0; col < 4; ++col)
        for (int row = 0; row < 4; ++row)
            for (int k = 0; k < 4; ++k) out[col * 4 + row] += a[k * 4 + row] * b[col * 4 + k];
    return out;
}

using Vec3 = std::array<float, 3>;
Vec3 subtract(Vec3 a, Vec3 b) { return {a[0] - b[0], a[1] - b[1], a[2] - b[2]}; }
float dot(Vec3 a, Vec3 b) { return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]; }
Vec3 cross(Vec3 a, Vec3 b) { return {a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]}; }
Vec3 normalize(Vec3 a) {
    float length = std::sqrt(dot(a, a));
    return {a[0] / length, a[1] / length, a[2] / length};
}

Mat4 lookAt(Vec3 eye, Vec3 target) {
    Vec3 f = normalize(subtract(target, eye));
    Vec3 s = normalize(cross(f, {0, 1, 0}));
    Vec3 u = cross(s, f);
    return {s[0], u[0], -f[0], 0, s[1], u[1], -f[1], 0, s[2], u[2], -f[2], 0, -dot(s, eye), -dot(u, eye), dot(f, eye), 1};
}

// Vulkan clip space: y points down and depth runs from 0 to 1.
Mat4 perspective(float fovY, float nearZ, float farZ) {
    float f = 1.0f / std::tan(fovY / 2);
    return {f, 0, 0, 0, 0, -f, 0, 0, 0, 0, farZ / (nearZ - farZ), -1, 0, 0, nearZ * farZ / (nearZ - farZ), 0};
}

Mat4 orthographic(float half, float nearZ, float farZ) {
    return {1 / half, 0, 0, 0, 0, -1 / half, 0, 0, 0, 0, 1 / (nearZ - farZ), 0, 0, 0, nearZ / (nearZ - farZ), 1};
}

struct FrameUbo {
    Mat4 viewProj;
    Mat4 lightViewProj;
    float lightDir[4];
    float animation[4];
};

struct Light {
    float positionRadius[4];
    float color[4];
};

const Light kLights[kLightCount] = {
    {{-2.5f, 1.2f, 1.0f, 2.5f}, {3.0f, 0.6f, 0.3f, 0}}, {{2.6f, 1.0f, 1.2f, 2.5f}, {0.3f, 2.5f, 0.6f, 0}},
    {{0.0f, 2.4f, -1.5f, 3.0f}, {0.8f, 0.8f, 3.0f, 0}},  {{0.2f, 0.3f, 1.0f, 1.5f}, {2.0f, 1.6f, 0.4f, 0}},
    {{40.0f, 1.0f, 0.0f, 2.0f}, {1, 1, 1, 0}},          {{-40.0f, 1.0f, 0.0f, 2.0f}, {1, 1, 1, 0}},
    {{0.0f, 40.0f, 0.0f, 2.0f}, {1, 1, 1, 0}},          {{0.0f, 1.0f, 40.0f, 2.0f}, {1, 1, 1, 0}},
};

struct Buffer {
    VkBuffer handle;
    VkDeviceMemory memory;
};

struct Image {
    VkImage handle;
    std::vector<VkImageView> mips;
    VkImageAspectFlags aspect;
};

struct Target {
    VkRenderPass pass;
    VkFramebuffer framebuffer;
    uint32_t size;
};

struct Pipeline {
    VkPipeline handle;
    VkPipelineLayout layout;
    VkDescriptorSetLayout setLayout;
};

// One descriptor of a set: a buffer, or an image with its sampler (no sampler for a storage image).
struct Binding {
    VkDescriptorType type;
    VkBuffer buffer = VK_NULL_HANDLE;
    VkImageView view = VK_NULL_HANDLE;
    VkSampler sampler = VK_NULL_HANDLE;
    VkImageLayout layout = VK_IMAGE_LAYOUT_UNDEFINED;
};

Binding uniform(const Buffer& b) { return {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, b.handle}; }
Binding storage(const Buffer& b) { return {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, b.handle}; }
Binding sampled(VkImageView view, VkSampler sampler, VkImageLayout layout = kSampled) {
    return {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VK_NULL_HANDLE, view, sampler, layout};
}
Binding storageImage(VkImageView view) {
    return {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, VK_NULL_HANDLE, view, VK_NULL_HANDLE, VK_IMAGE_LAYOUT_GENERAL};
}

int gValidationErrors = 0;

VKAPI_ATTR VkBool32 VKAPI_CALL onValidation(VkDebugUtilsMessageSeverityFlagBitsEXT, VkDebugUtilsMessageTypeFlagsEXT,
                                            const VkDebugUtilsMessengerCallbackDataEXT* data, void*) {
    ++gValidationErrors;
    std::fprintf(stderr, "validation: %s\n", data->pMessage);
    return VK_FALSE;
}

// Device, object factories and debug naming. Everything created is destroyed in reverse order.
class Gpu {
public:
    VkDevice device = VK_NULL_HANDLE;
    VkQueue queue = VK_NULL_HANDLE;
    VkCommandBuffer cmd = VK_NULL_HANDLE;

    Gpu(bool validate, bool labels) : labels_(labels) {
        createInstance(validate);
        createDevice();
    }

    ~Gpu() {
        for (auto it = cleanup_.rbegin(); it != cleanup_.rend(); ++it) (*it)();
    }

    template <typename Handle>
    void name(VkObjectType type, Handle handle, const std::string& text) {
        if (!labels_) return;
        VkDebugUtilsObjectNameInfoEXT info{VK_STRUCTURE_TYPE_DEBUG_UTILS_OBJECT_NAME_INFO_EXT};
        info.objectType = type;
        info.objectHandle = reinterpret_cast<uint64_t>(handle);
        info.pObjectName = text.c_str();
        CHECK(setName_(device, &info));
    }

    void beginLabel(const char* text) {
        if (!labels_) return;
        VkDebugUtilsLabelEXT label{VK_STRUCTURE_TYPE_DEBUG_UTILS_LABEL_EXT};
        label.pLabelName = text;
        beginLabel_(cmd, &label);
    }

    void endLabel() {
        if (labels_) endLabel_(cmd);
    }

    Buffer buffer(const std::string& text, VkDeviceSize size, VkBufferUsageFlags usage, const void* data = nullptr) {
        VkBufferCreateInfo info{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        info.size = size;
        info.usage = usage;
        Buffer out{};
        CHECK(vkCreateBuffer(device, &info, nullptr, &out.handle));
        defer([=, d = device] { vkDestroyBuffer(d, out.handle, nullptr); });
        VkMemoryRequirements need;
        vkGetBufferMemoryRequirements(device, out.handle, &need);
        out.memory = allocate(need, VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT | VK_MEMORY_PROPERTY_HOST_COHERENT_BIT);
        CHECK(vkBindBufferMemory(device, out.handle, out.memory, 0));
        std::vector<uint8_t> zeros(data ? 0 : size);
        write(out, data ? data : zeros.data(), size);
        name(VK_OBJECT_TYPE_BUFFER, out.handle, text);
        return out;
    }

    // Maps only for the duration of the write; nothing stays mapped during a captured frame.
    void write(const Buffer& buffer, const void* data, VkDeviceSize size) {
        void* mapped = nullptr;
        CHECK(vkMapMemory(device, buffer.memory, 0, VK_WHOLE_SIZE, 0, &mapped));
        std::memcpy(mapped, data, size);
        vkUnmapMemory(device, buffer.memory);
    }

    Image image(const std::string& text, VkFormat format, uint32_t size, VkImageUsageFlags usage, uint32_t mips = 1) {
        VkImageCreateInfo info{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        info.imageType = VK_IMAGE_TYPE_2D;
        info.format = format;
        info.extent = {size, size, 1};
        info.mipLevels = mips;
        info.arrayLayers = 1;
        info.samples = VK_SAMPLE_COUNT_1_BIT;
        info.usage = usage;
        Image out{};
        out.aspect = format == kDepthFormat ? VK_IMAGE_ASPECT_DEPTH_BIT : VK_IMAGE_ASPECT_COLOR_BIT;
        CHECK(vkCreateImage(device, &info, nullptr, &out.handle));
        defer([=, d = device] { vkDestroyImage(d, out.handle, nullptr); });
        VkMemoryRequirements need;
        vkGetImageMemoryRequirements(device, out.handle, &need);
        CHECK(vkBindImageMemory(device, out.handle, allocate(need, VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT), 0));
        name(VK_OBJECT_TYPE_IMAGE, out.handle, text);
        for (uint32_t mip = 0; mip < mips; ++mip) {
            VkImageViewCreateInfo view{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
            view.image = out.handle;
            view.viewType = VK_IMAGE_VIEW_TYPE_2D;
            view.format = format;
            view.subresourceRange = {out.aspect, mip, 1, 0, 1};
            VkImageView handle;
            CHECK(vkCreateImageView(device, &view, nullptr, &handle));
            defer([=, d = device] { vkDestroyImageView(d, handle, nullptr); });
            name(VK_OBJECT_TYPE_IMAGE_VIEW, handle, text + "_mip" + std::to_string(mip));
            out.mips.push_back(handle);
        }
        return out;
    }

    VkSampler sampler(const std::string& text, VkFilter filter) {
        VkSamplerCreateInfo info{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        info.magFilter = info.minFilter = filter;
        info.addressModeU = info.addressModeV = info.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        VkSampler out;
        CHECK(vkCreateSampler(device, &info, nullptr, &out));
        defer([=, d = device] { vkDestroySampler(d, out, nullptr); });
        name(VK_OBJECT_TYPE_SAMPLER, out, text);
        return out;
    }

    // A single-subpass render pass plus framebuffer. A depth attachment is listed after the color ones.
    Target target(const std::string& text, uint32_t size, const std::vector<VkImageView>& views,
                  const std::vector<VkAttachmentDescription>& attachments) {
        std::vector<VkAttachmentReference> colors;
        VkAttachmentReference depth{};
        bool hasDepth = false;
        for (uint32_t i = 0; i < attachments.size(); ++i) {
            if (attachments[i].format == kDepthFormat) {
                bool readOnly = attachments[i].initialLayout == kDepthRead;
                depth = {i, readOnly ? kDepthRead : VK_IMAGE_LAYOUT_DEPTH_STENCIL_ATTACHMENT_OPTIMAL};
                hasDepth = true;
            } else {
                colors.push_back({i, VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL});
            }
        }
        VkSubpassDescription subpass{};
        subpass.colorAttachmentCount = static_cast<uint32_t>(colors.size());
        subpass.pColorAttachments = colors.data();
        subpass.pDepthStencilAttachment = hasDepth ? &depth : nullptr;
        const VkAccessFlags any = VK_ACCESS_MEMORY_READ_BIT | VK_ACCESS_MEMORY_WRITE_BIT;
        const VkSubpassDependency dependencies[] = {
            {VK_SUBPASS_EXTERNAL, 0, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT,
             VK_ACCESS_MEMORY_WRITE_BIT, any, 0},
            {0, VK_SUBPASS_EXTERNAL, VK_PIPELINE_STAGE_ALL_GRAPHICS_BIT, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT,
             VK_ACCESS_MEMORY_WRITE_BIT, any, 0},
        };
        VkRenderPassCreateInfo info{VK_STRUCTURE_TYPE_RENDER_PASS_CREATE_INFO};
        info.attachmentCount = static_cast<uint32_t>(attachments.size());
        info.pAttachments = attachments.data();
        info.subpassCount = 1;
        info.pSubpasses = &subpass;
        info.dependencyCount = 2;
        info.pDependencies = dependencies;
        Target out{VK_NULL_HANDLE, VK_NULL_HANDLE, size};
        CHECK(vkCreateRenderPass(device, &info, nullptr, &out.pass));
        defer([=, d = device] { vkDestroyRenderPass(d, out.pass, nullptr); });
        name(VK_OBJECT_TYPE_RENDER_PASS, out.pass, text + "_pass");
        VkFramebufferCreateInfo fb{VK_STRUCTURE_TYPE_FRAMEBUFFER_CREATE_INFO};
        fb.renderPass = out.pass;
        fb.attachmentCount = static_cast<uint32_t>(views.size());
        fb.pAttachments = views.data();
        fb.width = fb.height = size;
        fb.layers = 1;
        CHECK(vkCreateFramebuffer(device, &fb, nullptr, &out.framebuffer));
        defer([=, d = device] { vkDestroyFramebuffer(d, out.framebuffer, nullptr); });
        name(VK_OBJECT_TYPE_FRAMEBUFFER, out.framebuffer, text + "_framebuffer");
        return out;
    }

    VkShaderModule shader(const std::string& directory, const std::string& file) {
        std::ifstream in(directory + "/" + file + ".spv", std::ios::binary);
        std::vector<char> code((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
        if (code.empty()) fail("cannot read shader " + file);
        VkShaderModuleCreateInfo info{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        info.codeSize = code.size();
        info.pCode = reinterpret_cast<const uint32_t*>(code.data());
        VkShaderModule out;
        CHECK(vkCreateShaderModule(device, &info, nullptr, &out));
        defer([=, d = device] { vkDestroyShaderModule(d, out, nullptr); });
        name(VK_OBJECT_TYPE_SHADER_MODULE, out, file);
        return out;
    }

    Pipeline computePipeline(const std::string& text, VkShaderModule module, const std::vector<Binding>& bindings) {
        Pipeline out = layout(text, VK_SHADER_STAGE_COMPUTE_BIT, bindings, 0);
        VkComputePipelineCreateInfo info{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        info.stage = stage(VK_SHADER_STAGE_COMPUTE_BIT, module);
        info.layout = out.layout;
        CHECK(vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &info, nullptr, &out.handle));
        keepPipeline(text, out.handle);
        return out;
    }

    struct GraphicsState {
        VkShaderModule vertex;
        VkShaderModule fragment = VK_NULL_HANDLE;
        uint32_t colorCount = 1;
        bool depthTest = false;
        bool depthWrite = false;
        bool blend = false;
        VkBlendFactor srcFactor = VK_BLEND_FACTOR_ONE;
        VkBlendFactor dstFactor = VK_BLEND_FACTOR_ONE;
        uint32_t pushSize = 0;
    };

    // Viewport and scissor are dynamic, so one pipeline serves targets of every size.
    Pipeline graphicsPipeline(const std::string& text, const Target& target, const GraphicsState& state,
                              const std::vector<Binding>& bindings) {
        Pipeline out = layout(text, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, bindings, state.pushSize);
        std::vector<VkPipelineShaderStageCreateInfo> stages{stage(VK_SHADER_STAGE_VERTEX_BIT, state.vertex)};
        if (state.fragment) stages.push_back(stage(VK_SHADER_STAGE_FRAGMENT_BIT, state.fragment));
        VkPipelineVertexInputStateCreateInfo vertexInput{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        VkPipelineInputAssemblyStateCreateInfo assembly{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        assembly.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
        VkPipelineViewportStateCreateInfo viewports{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        viewports.viewportCount = viewports.scissorCount = 1;
        const VkDynamicState dynamicStates[] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
        VkPipelineDynamicStateCreateInfo dynamic{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        dynamic.dynamicStateCount = 2;
        dynamic.pDynamicStates = dynamicStates;
        VkPipelineRasterizationStateCreateInfo raster{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        raster.cullMode = VK_CULL_MODE_NONE;
        raster.lineWidth = 1;
        VkPipelineMultisampleStateCreateInfo samples{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        samples.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
        VkPipelineDepthStencilStateCreateInfo depth{VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO};
        depth.depthTestEnable = state.depthTest;
        depth.depthWriteEnable = state.depthWrite;
        depth.depthCompareOp = VK_COMPARE_OP_LESS;
        VkPipelineColorBlendAttachmentState blendState{};
        blendState.blendEnable = state.blend;
        blendState.srcColorBlendFactor = blendState.srcAlphaBlendFactor = state.srcFactor;
        blendState.dstColorBlendFactor = blendState.dstAlphaBlendFactor = state.dstFactor;
        blendState.colorWriteMask = 0xf;
        std::vector<VkPipelineColorBlendAttachmentState> blendStates(state.colorCount, blendState);
        VkPipelineColorBlendStateCreateInfo blend{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        blend.attachmentCount = state.colorCount;
        blend.pAttachments = blendStates.data();
        VkGraphicsPipelineCreateInfo info{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        info.stageCount = static_cast<uint32_t>(stages.size());
        info.pStages = stages.data();
        info.pVertexInputState = &vertexInput;
        info.pInputAssemblyState = &assembly;
        info.pViewportState = &viewports;
        info.pRasterizationState = &raster;
        info.pMultisampleState = &samples;
        info.pDepthStencilState = &depth;
        info.pColorBlendState = &blend;
        info.pDynamicState = &dynamic;
        info.layout = out.layout;
        info.renderPass = target.pass;
        CHECK(vkCreateGraphicsPipelines(device, VK_NULL_HANDLE, 1, &info, nullptr, &out.handle));
        keepPipeline(text, out.handle);
        return out;
    }

    VkDescriptorSet set(const std::string& text, const Pipeline& pipeline, const std::vector<Binding>& bindings) {
        VkDescriptorSetAllocateInfo info{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        info.descriptorPool = descriptorPool_;
        info.descriptorSetCount = 1;
        info.pSetLayouts = &pipeline.setLayout;
        VkDescriptorSet out;
        CHECK(vkAllocateDescriptorSets(device, &info, &out));
        name(VK_OBJECT_TYPE_DESCRIPTOR_SET, out, text);
        for (uint32_t i = 0; i < bindings.size(); ++i) {
            const Binding& b = bindings[i];
            VkDescriptorBufferInfo bufferInfo{b.buffer, 0, VK_WHOLE_SIZE};
            VkDescriptorImageInfo imageInfo{b.sampler, b.view, b.layout};
            VkWriteDescriptorSet write{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
            write.dstSet = out;
            write.dstBinding = i;
            write.descriptorCount = 1;
            write.descriptorType = b.type;
            write.pBufferInfo = b.buffer ? &bufferInfo : nullptr;
            write.pImageInfo = b.view ? &imageInfo : nullptr;
            vkUpdateDescriptorSets(device, 1, &write, 0, nullptr);
        }
        return out;
    }

    void imageBarrier(const Image& image, VkImageLayout from, VkImageLayout to, VkPipelineStageFlags srcStage,
                      VkAccessFlags srcAccess, VkPipelineStageFlags dstStage, VkAccessFlags dstAccess) {
        VkImageMemoryBarrier barrier{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER};
        barrier.srcAccessMask = srcAccess;
        barrier.dstAccessMask = dstAccess;
        barrier.oldLayout = from;
        barrier.newLayout = to;
        barrier.srcQueueFamilyIndex = barrier.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        barrier.image = image.handle;
        barrier.subresourceRange = {image.aspect, 0, VK_REMAINING_MIP_LEVELS, 0, 1};
        vkCmdPipelineBarrier(cmd, srcStage, dstStage, 0, 0, nullptr, 0, nullptr, 1, &barrier);
    }

    void memoryBarrier(VkPipelineStageFlags srcStage, VkAccessFlags srcAccess, VkPipelineStageFlags dstStage,
                       VkAccessFlags dstAccess) {
        VkMemoryBarrier barrier{VK_STRUCTURE_TYPE_MEMORY_BARRIER, nullptr, srcAccess, dstAccess};
        vkCmdPipelineBarrier(cmd, srcStage, dstStage, 0, 1, &barrier, 0, nullptr, 0, nullptr);
    }

    void begin() {
        VkCommandBufferBeginInfo info{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        info.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        CHECK(vkBeginCommandBuffer(cmd, &info));
    }

    void submitAndWait() {
        CHECK(vkEndCommandBuffer(cmd));
        VkSubmitInfo submit{VK_STRUCTURE_TYPE_SUBMIT_INFO};
        submit.commandBufferCount = 1;
        submit.pCommandBuffers = &cmd;
        CHECK(vkQueueSubmit(queue, 1, &submit, VK_NULL_HANDLE));
        CHECK(vkQueueWaitIdle(queue));
    }

private:
    bool labels_;
    VkInstance instance_ = VK_NULL_HANDLE;
    VkPhysicalDevice physical_ = VK_NULL_HANDLE;
    VkDescriptorPool descriptorPool_ = VK_NULL_HANDLE;
    PFN_vkSetDebugUtilsObjectNameEXT setName_ = nullptr;
    PFN_vkCmdBeginDebugUtilsLabelEXT beginLabel_ = nullptr;
    PFN_vkCmdEndDebugUtilsLabelEXT endLabel_ = nullptr;
    std::vector<std::function<void()>> cleanup_;

    void defer(std::function<void()> destroy) { cleanup_.push_back(std::move(destroy)); }

    void createInstance(bool validate) {
        VkApplicationInfo app{VK_STRUCTURE_TYPE_APPLICATION_INFO};
        app.pApplicationName = "multipass";
        app.apiVersion = VK_API_VERSION_1_1;
        std::vector<const char*> extensions{VK_EXT_DEBUG_UTILS_EXTENSION_NAME};
        std::vector<const char*> layers;
        VkDebugUtilsMessengerCreateInfoEXT messenger{VK_STRUCTURE_TYPE_DEBUG_UTILS_MESSENGER_CREATE_INFO_EXT};
        messenger.messageSeverity = VK_DEBUG_UTILS_MESSAGE_SEVERITY_ERROR_BIT_EXT;
        messenger.messageType = VK_DEBUG_UTILS_MESSAGE_TYPE_VALIDATION_BIT_EXT;
        messenger.pfnUserCallback = onValidation;
        const VkValidationFeatureEnableEXT sync = VK_VALIDATION_FEATURE_ENABLE_SYNCHRONIZATION_VALIDATION_EXT;
        VkValidationFeaturesEXT features{VK_STRUCTURE_TYPE_VALIDATION_FEATURES_EXT};
        features.enabledValidationFeatureCount = 1;
        features.pEnabledValidationFeatures = &sync;
        VkInstanceCreateInfo info{VK_STRUCTURE_TYPE_INSTANCE_CREATE_INFO};
        info.pApplicationInfo = &app;
        if (validate) {
            layers.push_back("VK_LAYER_KHRONOS_validation");
            extensions.push_back(VK_EXT_VALIDATION_FEATURES_EXTENSION_NAME);
            features.pNext = &messenger;
            info.pNext = &features;
        }
        info.enabledLayerCount = static_cast<uint32_t>(layers.size());
        info.ppEnabledLayerNames = layers.data();
        info.enabledExtensionCount = static_cast<uint32_t>(extensions.size());
        info.ppEnabledExtensionNames = extensions.data();
        CHECK(vkCreateInstance(&info, nullptr, &instance_));
        defer([i = instance_] { vkDestroyInstance(i, nullptr); });
        if (validate) {
            auto create = load<PFN_vkCreateDebugUtilsMessengerEXT>("vkCreateDebugUtilsMessengerEXT");
            auto destroy = load<PFN_vkDestroyDebugUtilsMessengerEXT>("vkDestroyDebugUtilsMessengerEXT");
            VkDebugUtilsMessengerEXT handle;
            CHECK(create(instance_, &messenger, nullptr, &handle));
            defer([=, i = instance_] { destroy(i, handle, nullptr); });
        }
    }

    template <typename Function>
    Function load(const char* function) {
        auto out = reinterpret_cast<Function>(vkGetInstanceProcAddr(instance_, function));
        if (!out) fail(std::string("missing ") + function);
        return out;
    }

    // The first physical device and its first queue family with both graphics and compute.
    void createDevice() {
        uint32_t count = 1;
        VkResult found = vkEnumeratePhysicalDevices(instance_, &count, &physical_);
        if ((found != VK_SUCCESS && found != VK_INCOMPLETE) || count == 0) fail("no Vulkan device");
        uint32_t familyCount = 0;
        vkGetPhysicalDeviceQueueFamilyProperties(physical_, &familyCount, nullptr);
        std::vector<VkQueueFamilyProperties> families(familyCount);
        vkGetPhysicalDeviceQueueFamilyProperties(physical_, &familyCount, families.data());
        const VkQueueFlags wanted = VK_QUEUE_GRAPHICS_BIT | VK_QUEUE_COMPUTE_BIT;
        uint32_t family = 0;
        while (family < familyCount && (families[family].queueFlags & wanted) != wanted) ++family;
        if (family == familyCount) fail("no graphics and compute queue");

        const float priority = 1;
        VkDeviceQueueCreateInfo queueInfo{VK_STRUCTURE_TYPE_DEVICE_QUEUE_CREATE_INFO};
        queueInfo.queueFamilyIndex = family;
        queueInfo.queueCount = 1;
        queueInfo.pQueuePriorities = &priority;
        VkDeviceCreateInfo info{VK_STRUCTURE_TYPE_DEVICE_CREATE_INFO};
        info.queueCreateInfoCount = 1;
        info.pQueueCreateInfos = &queueInfo;
        CHECK(vkCreateDevice(physical_, &info, nullptr, &device));
        defer([d = device] { vkDestroyDevice(d, nullptr); });
        vkGetDeviceQueue(device, family, 0, &queue);
        setName_ = load<PFN_vkSetDebugUtilsObjectNameEXT>("vkSetDebugUtilsObjectNameEXT");
        beginLabel_ = load<PFN_vkCmdBeginDebugUtilsLabelEXT>("vkCmdBeginDebugUtilsLabelEXT");
        endLabel_ = load<PFN_vkCmdEndDebugUtilsLabelEXT>("vkCmdEndDebugUtilsLabelEXT");

        VkCommandPoolCreateInfo poolInfo{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        poolInfo.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        poolInfo.queueFamilyIndex = family;
        VkCommandPool pool;
        CHECK(vkCreateCommandPool(device, &poolInfo, nullptr, &pool));
        defer([=, d = device] { vkDestroyCommandPool(d, pool, nullptr); });
        VkCommandBufferAllocateInfo allocateInfo{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        allocateInfo.commandPool = pool;
        allocateInfo.commandBufferCount = 1;
        CHECK(vkAllocateCommandBuffers(device, &allocateInfo, &cmd));
        name(VK_OBJECT_TYPE_COMMAND_BUFFER, cmd, "frame_commands");

        const VkDescriptorPoolSize sizes[] = {{VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 16},
                                              {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 16},
                                              {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 32},
                                              {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 4}};
        VkDescriptorPoolCreateInfo descriptorInfo{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        descriptorInfo.maxSets = 32;
        descriptorInfo.poolSizeCount = 4;
        descriptorInfo.pPoolSizes = sizes;
        CHECK(vkCreateDescriptorPool(device, &descriptorInfo, nullptr, &descriptorPool_));
        defer([d = device, p = descriptorPool_] { vkDestroyDescriptorPool(d, p, nullptr); });
    }

    VkDeviceMemory allocate(const VkMemoryRequirements& need, VkMemoryPropertyFlags wanted) {
        VkPhysicalDeviceMemoryProperties properties;
        vkGetPhysicalDeviceMemoryProperties(physical_, &properties);
        for (uint32_t i = 0; i < properties.memoryTypeCount; ++i) {
            if (!(need.memoryTypeBits & (1u << i)) || (properties.memoryTypes[i].propertyFlags & wanted) != wanted) continue;
            VkMemoryAllocateInfo info{VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, nullptr, need.size, i};
            VkDeviceMemory out;
            CHECK(vkAllocateMemory(device, &info, nullptr, &out));
            defer([=, d = device] { vkFreeMemory(d, out, nullptr); });
            return out;
        }
        fail("no suitable memory type");
    }

    // Every binding is visible to all of the pipeline's stages; `bindings` only supplies the types.
    Pipeline layout(const std::string& text, VkShaderStageFlags stages, const std::vector<Binding>& bindings,
                    uint32_t pushSize) {
        std::vector<VkDescriptorSetLayoutBinding> entries;
        for (uint32_t i = 0; i < bindings.size(); ++i) entries.push_back({i, bindings[i].type, 1, stages, nullptr});
        VkDescriptorSetLayoutCreateInfo setInfo{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        setInfo.bindingCount = static_cast<uint32_t>(entries.size());
        setInfo.pBindings = entries.data();
        Pipeline out{};
        CHECK(vkCreateDescriptorSetLayout(device, &setInfo, nullptr, &out.setLayout));
        defer([=, d = device] { vkDestroyDescriptorSetLayout(d, out.setLayout, nullptr); });
        name(VK_OBJECT_TYPE_DESCRIPTOR_SET_LAYOUT, out.setLayout, text + "_set_layout");
        VkPushConstantRange push{stages, 0, pushSize};
        VkPipelineLayoutCreateInfo info{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        info.setLayoutCount = 1;
        info.pSetLayouts = &out.setLayout;
        info.pushConstantRangeCount = pushSize ? 1 : 0;
        info.pPushConstantRanges = &push;
        CHECK(vkCreatePipelineLayout(device, &info, nullptr, &out.layout));
        defer([=, d = device] { vkDestroyPipelineLayout(d, out.layout, nullptr); });
        name(VK_OBJECT_TYPE_PIPELINE_LAYOUT, out.layout, text + "_layout");
        return out;
    }

    static VkPipelineShaderStageCreateInfo stage(VkShaderStageFlagBits bit, VkShaderModule module) {
        VkPipelineShaderStageCreateInfo info{VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        info.stage = bit;
        info.module = module;
        info.pName = "main";
        return info;
    }

    void keepPipeline(const std::string& text, VkPipeline handle) {
        defer([=, d = device] { vkDestroyPipeline(d, handle, nullptr); });
        name(VK_OBJECT_TYPE_PIPELINE, handle, text);
    }
};

VkAttachmentDescription attachment(VkFormat format, VkAttachmentLoadOp load, VkImageLayout initial, VkImageLayout final) {
    VkAttachmentDescription out{};
    out.format = format;
    out.samples = VK_SAMPLE_COUNT_1_BIT;
    out.loadOp = load;
    out.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
    out.stencilLoadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
    out.stencilStoreOp = VK_ATTACHMENT_STORE_OP_DONT_CARE;
    out.initialLayout = initial;
    out.finalLayout = final;
    return out;
}

// The frame graph: resources, pipelines and the recorded passes.
class Renderer {
public:
    Renderer(Gpu& gpu, const Variant& variant, const std::string& shaders) : gpu_(gpu), variant_(variant) {
        createResources();
        createTargets();
        createPipelines(shaders);
        uploadInitialContents();
    }

    void writeFrameUbo(int frame) {
        FrameUbo ubo{};
        ubo.viewProj = multiply(perspective(0.87f, 0.5f, 30.0f), lookAt({0, 3.2f, 5.4f}, {0, 0.4f, 0}));
        const Vec3 sun{3, 6, 2};
        ubo.lightViewProj = multiply(orthographic(6, 1, 15), lookAt(sun, {0, 0, 0}));
        const Vec3 direction = normalize(sun);
        std::memcpy(ubo.lightDir, direction.data(), sizeof(direction));
        ubo.animation[0] = 0.2f * frame;
        gpu_.write(frameUbo_, &ubo, sizeof(ubo));
    }

    void record() {
        gpu_.begin();
        recordLightCull();
        recordShadow();
        recordGBuffer();
        recordLighting();
        if (variant_.redundantPass) fullscreen("DebugBlur", debugBlurTarget_, debugBlur_, debugBlurSet_);
        recordTransparent();
        for (uint32_t mip = 0; mip < kBloomMips; ++mip)
            fullscreen("BloomDown" + std::to_string(mip), downTargets_[mip], bloomDown_, downSets_[mip]);
        for (int mip = kBloomMips - 2; mip >= 0; --mip)
            fullscreen("BloomUp" + std::to_string(mip), upTargets_[mip], bloomUp_, upSets_[mip]);
        fullscreen("Composite", compositeTarget_, composite_, compositeSet_);
        recordHistoryCopy();
        recordReadback();
    }

private:
    Gpu& gpu_;
    Variant variant_;

    Buffer frameUbo_, lights_, lightList_, transparentArgs_, readback_, upload_;
    Image shadowMap_, albedo_, normal_, depth_, hdr_, bloom_, ldr_, history_, debugBlurImage_;
    std::array<Image, 3> textures_;
    VkSampler nearest_, linear_;

    Target shadowTarget_, gbufferTarget_, transparentTarget_, compositeTarget_, debugBlurTarget_;
    std::array<Target, kBloomMips> downTargets_;
    std::array<Target, kBloomMips - 1> upTargets_;

    Pipeline lightCull_, shadow_, gbuffer_, lighting_, transparent_, bloomDown_, bloomUp_, composite_, debugBlur_;

    VkDescriptorSet lightCullSet_, shadowSet_, lightingSet_, transparentSet_, compositeSet_, debugBlurSet_;
    std::array<VkDescriptorSet, 3> gbufferSets_;
    std::array<VkDescriptorSet, kBloomMips> downSets_;
    std::array<VkDescriptorSet, kBloomMips - 1> upSets_;

    static constexpr const char* kObjectNames[3] = {"ground", "cube_a", "cube_b"};

    void createResources() {
        const VkBufferUsageFlags ssbo = VK_BUFFER_USAGE_STORAGE_BUFFER_BIT;
        frameUbo_ = gpu_.buffer("frame_ubo", sizeof(FrameUbo), VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT);
        lights_ = gpu_.buffer("lights", sizeof(kLights), ssbo, kLights);
        lightList_ = gpu_.buffer("light_list", 16 + sizeof(kLights), ssbo);
        transparentArgs_ = gpu_.buffer("transparent_args", sizeof(VkDrawIndirectCommand),
                                       ssbo | VK_BUFFER_USAGE_INDIRECT_BUFFER_BIT);
        readback_ = gpu_.buffer("readback_buffer", kSize * kSize * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT);

        const VkImageUsageFlags color = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
        const VkImageUsageFlags depth = VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT;
        shadowMap_ = gpu_.image("shadow_map", kDepthFormat, kSize, depth);
        albedo_ = gpu_.image("gbuffer_albedo", kLdrFormat, kSize, color);
        normal_ = gpu_.image("gbuffer_normal", kHdrFormat, kSize, color);
        depth_ = gpu_.image("scene_depth", kDepthFormat, kSize, depth);
        hdr_ = gpu_.image("hdr_color", kHdrFormat, kSize, color | VK_IMAGE_USAGE_STORAGE_BIT);
        bloom_ = gpu_.image("bloom_chain", kHdrFormat, kSize / 2, color, kBloomMips);
        ldr_ = gpu_.image("ldr_output", kLdrFormat, kSize,
                          VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT);
        history_ = gpu_.image("history", kLdrFormat, kSize, VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT);
        if (variant_.redundantPass) debugBlurImage_ = gpu_.image("debug_blur", kHdrFormat, kSize, color);
        for (size_t i = 0; i < textures_.size(); ++i)
            textures_[i] = gpu_.image(std::string("tex_") + kObjectNames[i], kLdrFormat, kTextureSize,
                                      VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT);
        nearest_ = gpu_.sampler("nearest_sampler", VK_FILTER_NEAREST);
        linear_ = gpu_.sampler("linear_sampler", VK_FILTER_LINEAR);
    }

    void createTargets() {
        const auto clear = VK_ATTACHMENT_LOAD_OP_CLEAR;
        const auto load = VK_ATTACHMENT_LOAD_OP_LOAD;
        const auto discard = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
        const auto undefined = VK_IMAGE_LAYOUT_UNDEFINED;
        shadowTarget_ = gpu_.target("shadow", kSize, {shadowMap_.mips[0]},
                                    {attachment(kDepthFormat, clear, undefined, kDepthRead)});
        gbufferTarget_ = gpu_.target("gbuffer", kSize, {albedo_.mips[0], normal_.mips[0], depth_.mips[0]},
                                     {attachment(kLdrFormat, clear, undefined, kSampled),
                                      attachment(kHdrFormat, clear, undefined, kSampled),
                                      attachment(kDepthFormat, clear, undefined, kDepthRead)});
        transparentTarget_ = gpu_.target("transparent", kSize, {hdr_.mips[0], depth_.mips[0]},
                                         {attachment(kHdrFormat, load, kSampled, kSampled),
                                          attachment(kDepthFormat, load, kDepthRead, kDepthRead)});
        for (uint32_t mip = 0; mip < kBloomMips; ++mip)
            downTargets_[mip] = gpu_.target("bloom_down" + std::to_string(mip), (kSize / 2) >> mip, {bloom_.mips[mip]},
                                            {attachment(kHdrFormat, discard, undefined, kSampled)});
        for (uint32_t mip = 0; mip + 1 < kBloomMips; ++mip)
            upTargets_[mip] = gpu_.target("bloom_up" + std::to_string(mip), (kSize / 2) >> mip, {bloom_.mips[mip]},
                                          {attachment(kHdrFormat, load, kSampled, kSampled)});
        compositeTarget_ = gpu_.target("composite", kSize, {ldr_.mips[0]},
                                       {attachment(kLdrFormat, discard, undefined, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL)});
        if (variant_.redundantPass)
            debugBlurTarget_ = gpu_.target("debug_blur", kSize, {debugBlurImage_.mips[0]},
                                           {attachment(kHdrFormat, discard, undefined, kSampled)});
    }

    void createPipelines(const std::string& dir) {
        const std::vector<Binding> cull{uniform(frameUbo_), storage(lights_), storage(lightList_), storage(transparentArgs_)};
        lightCull_ = gpu_.computePipeline(
            "light_cull_pipeline", gpu_.shader(dir, "light_cull.comp"), cull);
        lightCullSet_ = gpu_.set("light_cull_set", lightCull_, cull);

        const std::vector<Binding> frameOnly{uniform(frameUbo_)};
        Gpu::GraphicsState state{gpu_.shader(dir, "shadow.vert")};
        state.colorCount = 0;
        state.depthTest = state.depthWrite = true;
        state.pushSize = sizeof(int);
        shadow_ = gpu_.graphicsPipeline("shadow_pipeline", shadowTarget_, state, frameOnly);
        shadowSet_ = gpu_.set("shadow_set", shadow_, frameOnly);

        state.vertex = gpu_.shader(dir, "gbuffer.vert");
        state.fragment = gpu_.shader(dir, "gbuffer.frag");
        state.colorCount = 2;
        std::array<std::vector<Binding>, 3> objects;
        for (size_t i = 0; i < objects.size(); ++i) {
            const Image& texture = textures_[variant_.wrongTexture && i == 1 ? 0 : i];
            objects[i] = {uniform(frameUbo_), sampled(texture.mips[0], linear_)};
        }
        gbuffer_ = gpu_.graphicsPipeline("gbuffer_pipeline", gbufferTarget_, state, objects[0]);
        for (size_t i = 0; i < objects.size(); ++i)
            gbufferSets_[i] = gpu_.set(std::string("gbuffer_set_") + kObjectNames[i], gbuffer_, objects[i]);

        const std::vector<Binding> light{uniform(frameUbo_),
                                         storage(lightList_),
                                         sampled(albedo_.mips[0], nearest_),
                                         sampled(normal_.mips[0], nearest_),
                                         sampled(depth_.mips[0], nearest_, kDepthRead),
                                         sampled(shadowMap_.mips[0], nearest_, kDepthRead),
                                         storageImage(hdr_.mips[0])};
        lighting_ = gpu_.computePipeline("lighting_pipeline", gpu_.shader(dir, "lighting.comp"), light);
        lightingSet_ = gpu_.set("lighting_set", lighting_, light);

        state = {gpu_.shader(dir, "transparent.vert"), gpu_.shader(dir, "transparent.frag")};
        state.depthTest = true;
        state.blend = true;
        state.srcFactor = variant_.wrongBlend ? VK_BLEND_FACTOR_ONE : VK_BLEND_FACTOR_SRC_ALPHA;
        state.dstFactor = variant_.wrongBlend ? VK_BLEND_FACTOR_ONE : VK_BLEND_FACTOR_ONE_MINUS_SRC_ALPHA;
        transparent_ = gpu_.graphicsPipeline("transparent_pipeline", transparentTarget_, state, frameOnly);
        transparentSet_ = gpu_.set("transparent_set", transparent_, frameOnly);

        const VkShaderModule triangle = gpu_.shader(dir, "fullscreen.vert");
        const VkShaderModule down = gpu_.shader(dir, "bloom_down.frag");
        for (uint32_t mip = 0; mip < kBloomMips; ++mip) {
            const std::vector<Binding> source{sampled(mip == 0 ? hdr_.mips[0] : bloom_.mips[mip - 1], linear_)};
            if (mip == 0) bloomDown_ = gpu_.graphicsPipeline("bloom_down_pipeline", downTargets_[0], {triangle, down}, source);
            downSets_[mip] = gpu_.set("bloom_down" + std::to_string(mip) + "_set", bloomDown_, source);
        }
        Gpu::GraphicsState additive{triangle, gpu_.shader(dir, "bloom_up.frag")};
        additive.blend = true;
        for (uint32_t mip = 0; mip + 1 < kBloomMips; ++mip) {
            const std::vector<Binding> source{sampled(bloom_.mips[mip + 1], linear_)};
            if (mip == 0) bloomUp_ = gpu_.graphicsPipeline("bloom_up_pipeline", upTargets_[0], additive, source);
            upSets_[mip] = gpu_.set("bloom_up" + std::to_string(mip) + "_set", bloomUp_, source);
        }

        const std::vector<Binding> inputs{sampled(hdr_.mips[0], linear_), sampled(bloom_.mips[0], linear_),
                                          sampled(history_.mips[0], linear_)};
        composite_ = gpu_.graphicsPipeline("composite_pipeline", compositeTarget_,
                                           {triangle, gpu_.shader(dir, "composite.frag")}, inputs);
        compositeSet_ = gpu_.set("composite_set", composite_, inputs);

        if (variant_.redundantPass) {
            const std::vector<Binding> source{sampled(hdr_.mips[0], linear_)};
            debugBlur_ = gpu_.graphicsPipeline("debug_blur_pipeline", debugBlurTarget_, {triangle, down}, source);
            debugBlurSet_ = gpu_.set("debug_blur_set", debugBlur_, source);
        }
    }

    // Fills the per-object textures with tinted checkerboards and clears `history` to black.
    void uploadInitialContents() {
        const uint8_t tints[3][3] = {{150, 150, 140}, {220, 70, 40}, {50, 190, 90}};
        const uint32_t textureBytes = kTextureSize * kTextureSize * 4;
        std::vector<uint8_t> pixels;
        for (const auto& tint : tints)
            for (uint32_t y = 0; y < kTextureSize; ++y)
                for (uint32_t x = 0; x < kTextureSize; ++x) {
                    const int shade = ((x / 8 + y / 8) % 2) ? 2 : 1;
                    for (int c = 0; c < 3; ++c) pixels.push_back(static_cast<uint8_t>(tint[c] * shade / 2));
                    pixels.push_back(255);
                }
        upload_ = gpu_.buffer("texture_upload", pixels.size(), VK_BUFFER_USAGE_TRANSFER_SRC_BIT, pixels.data());

        gpu_.begin();
        const auto top = VK_PIPELINE_STAGE_TOP_OF_PIPE_BIT;
        const auto transfer = VK_PIPELINE_STAGE_TRANSFER_BIT;
        const auto writable = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        for (size_t i = 0; i < textures_.size(); ++i) {
            gpu_.imageBarrier(textures_[i], VK_IMAGE_LAYOUT_UNDEFINED, writable, top, 0, transfer,
                              VK_ACCESS_TRANSFER_WRITE_BIT);
            VkBufferImageCopy region{};
            region.bufferOffset = i * textureBytes;
            region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
            region.imageExtent = {kTextureSize, kTextureSize, 1};
            vkCmdCopyBufferToImage(gpu_.cmd, upload_.handle, textures_[i].handle, writable, 1, &region);
            gpu_.imageBarrier(textures_[i], writable, kSampled, transfer, VK_ACCESS_TRANSFER_WRITE_BIT,
                              VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
        }
        gpu_.imageBarrier(history_, VK_IMAGE_LAYOUT_UNDEFINED, writable, top, 0, transfer, VK_ACCESS_TRANSFER_WRITE_BIT);
        const VkClearColorValue black{};
        const VkImageSubresourceRange all{VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        vkCmdClearColorImage(gpu_.cmd, history_.handle, writable, &black, 1, &all);
        gpu_.imageBarrier(history_, writable, kSampled, transfer, VK_ACCESS_TRANSFER_WRITE_BIT,
                          VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
        gpu_.submitAndWait();
    }

    void beginPass(const Target& target, uint32_t clearCount = 0, const VkClearValue* clears = nullptr) {
        VkRenderPassBeginInfo info{VK_STRUCTURE_TYPE_RENDER_PASS_BEGIN_INFO};
        info.renderPass = target.pass;
        info.framebuffer = target.framebuffer;
        info.renderArea = {{0, 0}, {target.size, target.size}};
        info.clearValueCount = clearCount;
        info.pClearValues = clears;
        vkCmdBeginRenderPass(gpu_.cmd, &info, VK_SUBPASS_CONTENTS_INLINE);
        const VkViewport viewport{0, 0, float(target.size), float(target.size), 0, 1};
        vkCmdSetViewport(gpu_.cmd, 0, 1, &viewport);
        vkCmdSetScissor(gpu_.cmd, 0, 1, &info.renderArea);
    }

    void bind(VkPipelineBindPoint point, const Pipeline& pipeline, VkDescriptorSet set) {
        vkCmdBindPipeline(gpu_.cmd, point, pipeline.handle);
        vkCmdBindDescriptorSets(gpu_.cmd, point, pipeline.layout, 0, 1, &set, 0, nullptr);
    }

    void drawObject(const Pipeline& pipeline, int object) {
        vkCmdPushConstants(gpu_.cmd, pipeline.layout, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0,
                           sizeof(object), &object);
        vkCmdDraw(gpu_.cmd, object == 0 ? 6 : 36, 1, 0, 0);
    }

    void fullscreen(const std::string& label, const Target& target, const Pipeline& pipeline, VkDescriptorSet set) {
        gpu_.beginLabel(label.c_str());
        beginPass(target);
        bind(VK_PIPELINE_BIND_POINT_GRAPHICS, pipeline, set);
        vkCmdDraw(gpu_.cmd, 3, 1, 0, 0);
        vkCmdEndRenderPass(gpu_.cmd);
        gpu_.endLabel();
    }

    void recordLightCull() {
        gpu_.beginLabel("LightCull");
        // The previous frame's readers of both outputs must finish before they are rewritten.
        gpu_.memoryBarrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT | VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT, 0,
                           VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT);
        bind(VK_PIPELINE_BIND_POINT_COMPUTE, lightCull_, lightCullSet_);
        vkCmdDispatch(gpu_.cmd, 1, 1, 1);
        gpu_.memoryBarrier(VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT,
                           VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT | VK_PIPELINE_STAGE_DRAW_INDIRECT_BIT,
                           VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_INDIRECT_COMMAND_READ_BIT);
        gpu_.endLabel();
    }

    void recordShadow() {
        gpu_.beginLabel("Shadow");
        VkClearValue clear{};
        clear.depthStencil = {1, 0};
        beginPass(shadowTarget_, 1, &clear);
        bind(VK_PIPELINE_BIND_POINT_GRAPHICS, shadow_, shadowSet_);
        for (int object = 0; object < 3; ++object) drawObject(shadow_, object);
        vkCmdEndRenderPass(gpu_.cmd);
        gpu_.endLabel();
    }

    void recordGBuffer() {
        gpu_.beginLabel("GBuffer");
        VkClearValue clears[3] = {};
        clears[2].depthStencil = {1, 0};
        beginPass(gbufferTarget_, 3, clears);
        for (int object = 0; object < 3; ++object) {
            bind(VK_PIPELINE_BIND_POINT_GRAPHICS, gbuffer_, gbufferSets_[object]);
            drawObject(gbuffer_, object);
        }
        vkCmdEndRenderPass(gpu_.cmd);
        gpu_.endLabel();
    }

    void recordLighting() {
        gpu_.beginLabel("Lighting");
        // hdr_color is fully overwritten, so its previous contents are discarded.
        gpu_.imageBarrier(hdr_, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_GENERAL, VK_PIPELINE_STAGE_ALL_COMMANDS_BIT, 0,
                          VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT, VK_ACCESS_SHADER_WRITE_BIT);
        bind(VK_PIPELINE_BIND_POINT_COMPUTE, lighting_, lightingSet_);
        vkCmdDispatch(gpu_.cmd, kSize / 8, kSize / 8, 1);
        gpu_.imageBarrier(hdr_, VK_IMAGE_LAYOUT_GENERAL, kSampled, VK_PIPELINE_STAGE_COMPUTE_SHADER_BIT,
                          VK_ACCESS_SHADER_WRITE_BIT,
                          VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT | VK_PIPELINE_STAGE_COLOR_ATTACHMENT_OUTPUT_BIT,
                          VK_ACCESS_SHADER_READ_BIT | VK_ACCESS_COLOR_ATTACHMENT_READ_BIT);
        gpu_.endLabel();
    }

    void recordTransparent() {
        gpu_.beginLabel("Transparent");
        beginPass(transparentTarget_);
        bind(VK_PIPELINE_BIND_POINT_GRAPHICS, transparent_, transparentSet_);
        vkCmdDrawIndirect(gpu_.cmd, transparentArgs_.handle, 0, 1, sizeof(VkDrawIndirectCommand));
        vkCmdEndRenderPass(gpu_.cmd);
        gpu_.endLabel();
    }

    void recordHistoryCopy() {
        gpu_.beginLabel("HistoryCopy");
        const auto transfer = VK_PIPELINE_STAGE_TRANSFER_BIT;
        const auto writable = VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL;
        gpu_.imageBarrier(history_, kSampled, writable, VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, 0, transfer,
                          VK_ACCESS_TRANSFER_WRITE_BIT);
        VkImageCopy region{};
        region.srcSubresource = region.dstSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.extent = {kSize, kSize, 1};
        vkCmdCopyImage(gpu_.cmd, ldr_.handle, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, history_.handle, writable, 1, &region);
        gpu_.imageBarrier(history_, writable, kSampled, transfer, VK_ACCESS_TRANSFER_WRITE_BIT,
                          VK_PIPELINE_STAGE_FRAGMENT_SHADER_BIT, VK_ACCESS_SHADER_READ_BIT);
        gpu_.endLabel();
    }

    void recordReadback() {
        gpu_.beginLabel("Readback");
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.imageExtent = {kSize, kSize, 1};
        vkCmdCopyImageToBuffer(gpu_.cmd, ldr_.handle, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, readback_.handle, 1, &region);
        gpu_.memoryBarrier(VK_PIPELINE_STAGE_TRANSFER_BIT, VK_ACCESS_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                           VK_ACCESS_HOST_READ_BIT);
        gpu_.endLabel();
    }
};

// The in-application API of the RenderDoc layer that the Vulkan loader has already loaded.
RENDERDOC_API_1_6_0* renderDocApi() {
    void* library = dlopen("librenderdoc.so", RTLD_NOW | RTLD_NOLOAD);
    if (!library) fail("librenderdoc.so is not loaded; is the capture layer enabled?");
    auto get = reinterpret_cast<pRENDERDOC_GetAPI>(dlsym(library, "RENDERDOC_GetAPI"));
    RENDERDOC_API_1_6_0* api = nullptr;
    if (!get || get(eRENDERDOC_API_Version_1_6_0, reinterpret_cast<void**>(&api)) != 1) fail("no RenderDoc API 1.6.0");
    return api;
}

}  // namespace

int main(int argc, char** argv) {
    std::string variantName = "good", shaders, captureTemplate;
    bool validate = false;
    for (int i = 1; i < argc; ++i) {
        const std::string option = argv[i];
        if (option == "--validate") validate = true;
        else if (option == "--variant" && i + 1 < argc) variantName = argv[++i];
        else if (option == "--shaders" && i + 1 < argc) shaders = argv[++i];
        else if (option == "--capture" && i + 1 < argc) captureTemplate = argv[++i];
        else fail("unknown argument " + option);
    }
    if (shaders.empty() || validate == !captureTemplate.empty()) fail("need --shaders and one of --validate, --capture");

    const Variant variant = parseVariant(variantName);
    {
        Gpu gpu(validate, variant.labels);
        Renderer renderer(gpu, variant, shaders);
        RENDERDOC_API_1_6_0* renderDoc = nullptr;
        if (!captureTemplate.empty()) {
            renderDoc = renderDocApi();
            renderDoc->SetCaptureFilePathTemplate(captureTemplate.c_str());
        }
        // Warm-up frames give `history` real contents from the previous frame.
        for (int frame = 0; frame <= kCapturedFrame; ++frame) {
            renderer.writeFrameUbo(frame);
            const bool capture = renderDoc && frame == kCapturedFrame;
            if (capture) renderDoc->StartFrameCapture(nullptr, nullptr);
            renderer.record();
            gpu.submitAndWait();
            if (capture && !renderDoc->EndFrameCapture(nullptr, nullptr)) fail("capture failed");
        }
    }
    if (validate) std::printf("%s: %d validation errors\n", variantName.c_str(), gValidationErrors);
    return gValidationErrors == 0 ? 0 : 1;
}
