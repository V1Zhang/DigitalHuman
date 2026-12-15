var pc = null;
var currentAvatar = null;
var avatarCatalog = [];
var llmHasSavedChoice = false;
var llmState = (function() {
    var stored = null;
    try {
        stored = JSON.parse(window.localStorage.getItem("livetalking.llm") || "null");
    } catch (error) {
        stored = null;
    }
    if (stored && typeof stored === "object") {
        llmHasSavedChoice = true;
        return {
            enabled: !!stored.enabled,
            provider: String(stored.provider || "deepseek"),
            model: String(stored.model || "deepseek-chat")
        };
    }
    return {
        enabled: false,
        provider: "deepseek",
        model: "deepseek-chat"
    };
})();

function saveLlmState() {
    try {
        window.localStorage.setItem("livetalking.llm", JSON.stringify({
            enabled: !!llmState.enabled,
            provider: llmState.provider,
            model: llmState.model
        }));
    } catch (error) {
        console.error(error);
    }
}
var cameraState = {
    stream: null,
    photoBlob: null,
    photoFilename: "camera.jpg",
    photoUrl: null,
    captureId: null,
    captureAge: null,
    previewUrl: null,
    flowToken: 0,
    countdownTimer: null,
    busy: false
};
var videoViewportState = {
    baseVideoWidth: 0,
    baseVideoHeight: 0,
    defaultViewportHeight: 0,
    minWidth: 280,
    minHeight: 220,
    maxHeight: 720
};
var choiceState = {
    initialized: false,
    dialogStarted: false,
    treeId: "daily_chat",
    current: null,
    path: [],
    stateVersion: 0,
    playbackId: 0
};
var choiceDisplayWindow = null;
var choiceDisplayMode = new URLSearchParams(window.location.search).get("display") === "choices";
var gameState = { id: "" };
var durationState = { startedAt: null, elapsed: 0 };
var durationTicker = null;

function refreshDurationState() {
    var clock = document.getElementById("side-duration");
    if (!clock) {
        return;
    }
    if (durationTicker) {
        window.clearInterval(durationTicker);
        durationTicker = null;
    }
    durationTicker = window.setInterval(function () {
        if (!durationState.startedAt) {
            return;
        }
        var total = Math.floor(durationState.elapsed + (Date.now() - durationState.startedAt) / 1000);
        var h = String(Math.floor(total / 3600)).padStart(2, "0");
        var m = String(Math.floor((total % 3600) / 60)).padStart(2, "0");
        var s = String(total % 60).padStart(2, "0");
        clock.textContent = h + ":" + m + ":" + s;
        var round = document.getElementById("side-round");
        if (round) {
            round.textContent = Math.max(1, choiceState.path.length || 0) + " / 10";
        }
    }, 1000);
    // 每次打开对话页时重置
    durationState.startedAt = Date.now();
    durationState.elapsed = 0;
    clock.textContent = "00:00:00";
}
var ssvepState = {
    enabled: false,
    originalColor: false,
    rafId: null,
    startTime: null,
    actualFps: 60,
    refreshReady: false,
    defaultFrequencies: [12.8, 11.2, 8.8],
    defaultPhases: [0, 0, 0],
    targets: []
};

var ssvepTrials = typeof SsvepStimulusTrials === "undefined" ? null
    : new SsvepStimulusTrials(function(marker) {
        fetch("/choice/ssvep/epoch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(marker)
        }).then(function(response) {
            if (!response.ok) throw new Error("HTTP " + response.status);
        }).catch(function(error) {
            console.warn("SSVEP epoch could not be sent:", error);
        });
    });

document.addEventListener("visibilitychange", function() {
    if (document.hidden && ssvepTrials) ssvepTrials.reset();
});

function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, function(ch) {
        return {
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            "\"": "&quot;",
            "'": "&#39;"
        }[ch];
    });
}

function buildAvatarPlaceholder(avatar) {
    var title = escapeHtml(avatar.name || avatar.id || "Avatar");
    return "data:image/svg+xml;charset=UTF-8," + encodeURIComponent(
        "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 480 600'>" +
        "<defs><linearGradient id='g' x1='0' x2='1' y1='0' y2='1'>" +
        "<stop stop-color='#dce8ff' offset='0%'/>" +
        "<stop stop-color='#f7fbff' offset='100%'/>" +
        "</linearGradient></defs>" +
        "<rect width='480' height='600' fill='url(#g)'/>" +
        "<circle cx='240' cy='190' r='58' fill='#1149d8' opacity='0.75'/>" +
        "<rect x='150' y='266' width='180' height='132' rx='58' fill='#1149d8' opacity='0.72'/>" +
        "<text x='240' y='470' font-size='34' text-anchor='middle' fill='#122033' font-family='Segoe UI, Arial, sans-serif' font-weight='700'>" + title + "</text>" +
        "<text x='240' y='512' font-size='20' text-anchor='middle' fill='#66758a' font-family='Segoe UI, Arial, sans-serif'>LiveTalking</text>" +
        "</svg>"
    );
}

function normalizeAvatarCatalog(avatars) {
    return avatars.map(function(avatar, index) {
        var normalized = {
            id: avatar.id,
            name: avatar.name || avatar.id,
            description: avatar.description || ("数字人角色" + (index + 1)),
            image: avatar.image || null,
            available: avatar.available !== false,
            reason: avatar.reason || ""
        };
        normalized.cameraCapture = avatar.camera_capture === true;
        normalized.historyAvatar = avatar.history_avatar === true;
        normalized.placeholder = buildAvatarPlaceholder(normalized);
        normalized.badge = "角色 " + (index + 1);
        return normalized;
    });
}

function getAvatarById(avatarId) {
    return avatarCatalog.find(function(item) {
        return item.id === avatarId;
    }) || null;
}

function ensureCurrentAvatar() {
    if (!currentAvatar && avatarCatalog.length > 0) {
        currentAvatar = avatarCatalog[0];
    }
}

function isCameraAvatar(avatar) {
    return Boolean(avatar && avatar.cameraCapture);
}

function isSelfDialogueReady() {
    return isCameraAvatar(currentAvatar) && cameraState.captureId && cameraState.captureAge !== null;
}

function setCameraStatus(message, isError) {
    $("#camera-status")
        .text(message)
        .toggleClass("error", Boolean(isError));
}

function stopCameraTracks() {
    if (cameraState.stream) {
        cameraState.stream.getTracks().forEach(function(track) {
            track.stop();
        });
        cameraState.stream = null;
    }
    var preview = document.getElementById("camera-preview");
    if (preview) {
        preview.srcObject = null;
    }
}

function resetCameraPhoto() {
    cameraState.photoBlob = null;
    cameraState.photoFilename = "camera.jpg";
    if (cameraState.photoUrl) {
        URL.revokeObjectURL(cameraState.photoUrl);
        cameraState.photoUrl = null;
    }
    $("#camera-photo-preview").attr("hidden", "hidden").attr("src", "");
    $("#camera-preview, #camera-guide").prop("hidden", false);
    $("#camera-retake, #camera-confirm").prop("hidden", true);
    $("#camera-age-field").prop("hidden", true);
    $("#camera-take-photo").prop("hidden", false).prop("disabled", !cameraState.stream);
}

function setCameraUploadBusy(busy) {
    cameraState.busy = busy;
    $("#camera-confirm, #camera-retake, #camera-upload-image, #camera-target-age, input[name='camera-voice-group']")
        .prop("disabled", busy);
    $("#camera-take-photo").prop("disabled", busy || !cameraState.stream);
}

function updateCameraLabels() {
    var ageGame = gameState.id === "age";
    $("#camera-capture-title").text(ageGame ? "自拍生成不同年龄的自己" : "自拍或上传当前会话人像");
    $("#camera-confirm-label").text(ageGame ? "生成年龄人像" : "确认使用照片");
}

function closeCameraCapture() {
    cameraState.flowToken += 1;
    window.clearInterval(cameraState.countdownTimer);
    cameraState.countdownTimer = null;
    $("#camera-countdown").removeClass("active").text("");
    stopCameraTracks();
    resetCameraPhoto();
    setCameraUploadBusy(false);
    $("#camera-capture-panel").removeClass("active");
}

function selectUploadedAvatarImage(event) {
    var file = event.target.files && event.target.files[0];
    event.target.value = "";
    if (!file || cameraState.busy) {
        return;
    }
    var supportedTypes = {
        "image/jpeg": "uploaded.jpg",
        "image/png": "uploaded.png",
        "image/webp": "uploaded.webp"
    };
    var uploadFilename = supportedTypes[file.type];
    if (!uploadFilename) {
        setCameraStatus(cameraErrorMessage("unsupported_image_format"), true);
        return;
    }
    if (file.size > 8 * 1024 * 1024) {
        setCameraStatus(cameraErrorMessage("camera_image_too_large"), true);
        return;
    }

    cameraState.flowToken += 1;
    cancelUnclaimedCapture();
    stopCameraTracks();
    resetCameraPhoto();
    cameraState.photoBlob = file;
    cameraState.photoFilename = uploadFilename;
    cameraState.photoUrl = URL.createObjectURL(file);
    updateCameraLabels();
    $("#camera-capture-panel").addClass("active");
    $("#enter-chat-btn").prop("disabled", true);
    $("#camera-photo-preview")
        .attr("src", cameraState.photoUrl)
        .removeAttr("hidden")
        .css("display", "block");
    $("#camera-preview, #camera-guide, #camera-take-photo, #camera-retake")
        .prop("hidden", true);
    $("#camera-confirm").prop("hidden", false);
    $("#camera-age-field").prop("hidden", gameState.id !== "age");
    setCameraStatus(gameState.id === "age" ? "照片已就绪，请选择目标年龄。" : "照片已就绪，请确认使用。", false);
}

function llmModelLabel() {
    var label = $("#llm-model option:selected").text();
    if (!label) {
        label = $("#llm-model-live option:selected").text();
    }
    return label || "未选择模型";
}

function updateLlmSettingsUi() {
    var enabled = !!llmState.enabled;
    $("#llm-enabled").prop("checked", enabled);
    $("#llm-enabled-live").prop("checked", enabled);
    $("#llm-model").prop("disabled", !enabled);
    $("#llm-model-live").prop("disabled", !enabled);
    if (llmState.model) {
        $("#llm-model").val(llmState.model);
        $("#llm-model-live").val(llmState.model);
    }
    var label = llmModelLabel();
    $("#llm-settings-note").text(
        enabled
            ? "已启用 " + label + "，聊天输入将实时生成。"
            : "当前使用预制选项对话。"
    );
    $("#llm-live-note").text(
        enabled ? "已接入：" + label : "未接入：使用预制选项对话"
    );
}

function fillLlmSelect(select, providers) {
    select.empty();
    providers.forEach(function(provider) {
        var group = $("<optgroup>")
            .attr("label", provider.name)
            .attr("data-provider", provider.id);
        (provider.models || []).forEach(function(model) {
            group.append($("<option>").val(model.id).text(model.name));
        });
        select.append(group);
    });
}

function loadLlmOptions(attempt) {
    attempt = attempt || 0;
    return fetch("/api/llm/options")
        .then(function(response) {
            return response.json();
        })
        .then(function(payload) {
            if (payload.code !== 0 || !payload.data) {
                throw new Error(payload.msg || "LLM options failed");
            }
            var providers = payload.data.providers || [];
            fillLlmSelect($("#llm-model"), providers);
            fillLlmSelect($("#llm-model-live"), providers);
            var savedModelExists = $("#llm-model option").filter(function() {
                return this.value === llmState.model;
            }).length > 0;
            if (!llmHasSavedChoice || !savedModelExists) {
                llmState.provider = payload.data.default_provider || llmState.provider;
                llmState.model = payload.data.default_model || llmState.model;
            }
            console.log("LLM options loaded:", payload.data.config_path || "", providers.length, "providers");
            updateLlmSettingsUi();
        })
        .catch(function(error) {
            console.error(error);
            if (attempt < 2) {
                return new Promise(function(resolve) {
                    setTimeout(function() {
                        resolve(loadLlmOptions(attempt + 1));
                    }, 1500);
                });
            }
            updateLlmSettingsUi();
            $("#llm-live-note").text("模型列表加载失败：" + error.message);
            $("#llm-settings-note").text("模型列表加载失败：" + error.message);
        });
}

function cancelReadyCapture(captureId) {
    if (!captureId) {
        return Promise.resolve();
    }
    return postJson("/api/avatar-captures/cancel", {
        capture_id: captureId
    }).catch(function() {
        // TTL cleanup remains authoritative if the browser disappears mid-request.
    });
}

function cancelUnclaimedCapture() {
    var captureId = cameraState.captureId;
    cameraState.captureId = null;
    cameraState.captureAge = null;
    if (cameraState.previewUrl) {
        var cameraAvatar = avatarCatalog.find(isCameraAvatar);
        if (cameraAvatar) {
            cameraAvatar.image = null;
        }
        URL.revokeObjectURL(cameraState.previewUrl);
        cameraState.previewUrl = null;
    }
    if (!ensureSessionReady()) {
        return cancelReadyCapture(captureId);
    }
    return Promise.resolve();
}

function cameraErrorMessage(code) {
    var messages = {
        camera_capture_unavailable: "当前服务未启用自拍数字人。",
        camera_image_too_large: "照片过大，请选择小于 8 MiB 的照片。",
        unsupported_image_format: "请选择 JPEG、PNG 或 WebP 照片。",
        image_decode_failed: "无法读取这张照片，请重新拍摄或上传。",
        no_face_detected: "没有检测到清晰的人脸。",
        multiple_faces_detected: "请确保画面中只有一张人脸。",
        face_too_small: "人脸或照片太小，请靠近摄像头或换一张照片。",
        face_confidence_too_low: "请在光线充足的环境中正面拍摄。",
        invalid_voice_group: "请选择可用的音色。",
        capture_rate_limited: "提交过于频繁，请稍后重试。",
        capture_capacity_reached: "当前有较多生成请求，请稍后重试。",
        capture_validation_failed: "处理照片失败，请重试。",
        invalid_target_age: "请输入 1 至 120 岁的整数。",
        flux_unavailable: "年龄生成功能暂不可用，请检查 FLUX.2 服务。",
        flux_busy: "FLUX.2 正在生成另一张人像，请稍后重试。",
        flux_timeout: "人像生成超时，请重试。",
        flux_generation_failed: "人像生成失败，请重试或换一张照片。"
    };
    return messages[code] || "无法处理照片，请重试。";
}

function openCameraCapture() {
    closeCameraCapture();
    if (gameState.id === "age" && (pc || ensureSessionReady())) {
        stop();
    }
    cancelUnclaimedCapture();
    var flowToken = cameraState.flowToken;
    updateCameraLabels();
    $("#camera-target-age").val("");
    $("#camera-capture-panel").addClass("active");
    $("#enter-chat-btn").prop("disabled", true);
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        setCameraStatus("摄像头仅在 HTTPS 或本机地址可用，你也可以选择本地照片。", true);
        return;
    }
    setCameraStatus("正在请求摄像头权限…", false);
    navigator.mediaDevices.getUserMedia({
        video: {
            facingMode: "user",
            width: { ideal: 1280 },
            height: { ideal: 720 }
        },
        audio: false
    }).then(function(stream) {
        if (flowToken !== cameraState.flowToken) {
            stream.getTracks().forEach(function(track) { track.stop(); });
            return;
        }
        cameraState.stream = stream;
        document.getElementById("camera-preview").srcObject = stream;
        $("#camera-take-photo").prop("disabled", false);
        setCameraStatus("摄像头已就绪，请正对镜头拍照。", false);
    }).catch(function(error) {
        if (flowToken === cameraState.flowToken) {
            setCameraStatus("无法使用摄像头，你可以选择本地照片。", true);
        }
    });
}

function captureCameraPhoto() {
    if (!cameraState.stream || cameraState.busy) {
        return;
    }
    cameraState.busy = true;
    $("#camera-take-photo").prop("disabled", true);
    var countdown = $("#camera-countdown").addClass("active");
    var seconds = 3;
    var flowToken = cameraState.flowToken;
    countdown.text(seconds);
    cameraState.countdownTimer = window.setInterval(function() {
        seconds -= 1;
        if (seconds > 0) {
            countdown.text(seconds);
            return;
        }
        window.clearInterval(cameraState.countdownTimer);
        cameraState.countdownTimer = null;
        countdown.removeClass("active").text("");
        var video = document.getElementById("camera-preview");
        var canvas = document.getElementById("camera-canvas");
        var sourceWidth = video.videoWidth;
        var sourceHeight = video.videoHeight;
        if (!sourceWidth || !sourceHeight) {
            cameraState.busy = false;
            $("#camera-take-photo").prop("disabled", false);
            setCameraStatus("摄像头画面尚未就绪，请重试。", true);
            return;
        }
        var scale = Math.min(1, 1920 / Math.max(sourceWidth, sourceHeight));
        canvas.width = Math.round(sourceWidth * scale);
        canvas.height = Math.round(sourceHeight * scale);
        var context = canvas.getContext("2d");
        context.save();
        context.translate(canvas.width, 0);
        context.scale(-1, 1);
        context.drawImage(video, 0, 0, canvas.width, canvas.height);
        context.restore();
        canvas.toBlob(function(blob) {
            if (flowToken !== cameraState.flowToken) {
                return;
            }
            cameraState.busy = false;
            if (!blob) {
                setCameraStatus("拍照失败，请重试。", true);
                $("#camera-take-photo").prop("disabled", false);
                return;
            }
            cameraState.photoBlob = blob;
            cameraState.photoFilename = "camera.jpg";
            cameraState.photoUrl = URL.createObjectURL(blob);
            $("#camera-photo-preview")
                .attr("src", cameraState.photoUrl)
                .prop("hidden", false);
            $("#camera-preview, #camera-guide, #camera-take-photo").prop("hidden", true);
            $("#camera-retake, #camera-confirm").prop("hidden", false);
            $("#camera-age-field").prop("hidden", gameState.id !== "age");
            setCameraStatus(gameState.id === "age" ? "照片已就绪，请选择目标年龄。" : "照片已就绪，请确认使用。", false);
        }, "image/jpeg", 0.92);
    }, 1000);
}

async function uploadCameraCapture() {
    if (!cameraState.photoBlob || cameraState.busy) {
        return;
    }
    var age = null;
    if (gameState.id === "age") {
        var field = document.getElementById("camera-target-age");
        if (!field.reportValidity()) {
            return;
        }
        age = field.valueAsNumber;
    }
    var cameraAvatar = avatarCatalog.find(isCameraAvatar);
    if (!cameraAvatar || !cameraAvatar.available) {
        setCameraStatus("自拍数字人暂不可用。", true);
        return;
    }
    var flowToken = cameraState.flowToken;
    setCameraUploadBusy(true);
    setCameraStatus(age === null ? "正在检查照片…" : "正在检查照片并用 FLUX.2 生成 " + age + " 岁的你…", false);
    var voiceGroup = $('input[name="camera-voice-group"]:checked').val();
    var form = new FormData();
    form.append("image", cameraState.photoBlob, cameraState.photoFilename);
    form.append("voice_group", voiceGroup);
    if (age !== null) {
        form.append("target_age", String(age));
    }
    try {
        var response = await fetch("/api/avatar-captures", { method: "POST", body: form });
        var payload = await response.json();
        var data = payload.data;
        if (!response.ok || payload.code !== 0 || !data || !data.capture_id) {
            throw new Error(payload.msg || "capture_validation_failed");
        }
        if (flowToken !== cameraState.flowToken) {
            cancelReadyCapture(data.capture_id);
            return;
        }
        if (age !== null && data.target_age !== age) {
            cancelReadyCapture(data.capture_id);
            throw new Error("capture_validation_failed");
        }

        if (age !== null) {
            var preview = null;
            var previewPath = "/api/avatar-captures/" + encodeURIComponent(data.capture_id) + "/preview";
            if (data.preview_image === previewPath) {
                preview = await fetch(previewPath, { cache: "no-store" }).then(function(result) {
                    return result.ok ? result.blob() : null;
                }).catch(function() { return null; });
            }
            if (flowToken !== cameraState.flowToken) {
                cancelReadyCapture(data.capture_id);
                return;
            }
            cameraState.previewUrl = preview ? URL.createObjectURL(preview) : null;
            cameraAvatar.image = cameraState.previewUrl;
            resetCameraPhoto();
        } else {
            cameraAvatar.image = cameraState.photoUrl;
        }
        cameraState.captureId = data.capture_id;
        cameraState.captureAge = age;
        setCurrentAvatar(cameraAvatar.id);
        if (age !== null && Number.isFinite(data.generation_seconds)) {
            $("#conversation-avatar-note").text("已生成 " + age + " 岁的自己，耗时 " + data.generation_seconds.toFixed(1) + " 秒");
        }
        stopCameraTracks();
        $("#camera-capture-panel").removeClass("active");
        switchPage("conversation");
    } catch (error) {
        if (flowToken === cameraState.flowToken) {
            setCameraStatus(cameraErrorMessage(error.message), true);
        }
    } finally {
        if (flowToken === cameraState.flowToken) {
            setCameraUploadBusy(false);
        }
    }
}

function updateConnectionStatus(status) {
    var statusIndicator = $("#connection-status");
    var statusText = $("#status-text");

    statusIndicator.removeClass("status-connected status-disconnected status-connecting");

    switch (status) {
        case "connected":
            statusIndicator.addClass("status-connected");
            statusText.text("connected");
            break;
        case "connecting":
            statusIndicator.addClass("status-connecting");
            statusText.text("connecting...");
            break;
        default:
            statusIndicator.addClass("status-disconnected");
            statusText.text("disconnected");
            break;
    }
    if (!choiceDisplayMode) {
        try {
            localStorage.setItem("livetalking.connectionStatus", status);
            if (currentAvatar) {
                localStorage.setItem("livetalking.avatarId", currentAvatar.id);
            }
        } catch (error) {
            console.warn("Unable to share connection status", error);
        }
    }
}

function addChatMessage(message, type) {
    var messageType = type || "user";
    var messageClass = messageType === "user" ? "user-message" : "system-message";
    var sender = messageType === "user" ? "User" : "System";
    var messageElement = $(
        '<div class="asr-text ' + messageClass + '">' +
            escapeHtml(sender) + ": " + escapeHtml(message) +
        "</div>"
    );

    $("#chat-messages").append(messageElement);
    var container = document.getElementById("chat-messages");
    container.scrollTop = container.scrollHeight;
}

function ensureSessionReady() {
    var sessionid = String(document.getElementById("sessionid").value || "0");
    return sessionid && sessionid !== "0";
}

function getViewportElements() {
    return {
        shell: document.getElementById("video-viewport"),
        wrapper: document.getElementById("video-viewport-wrap"),
        video: document.getElementById("video")
    };
}

function updateViewportControls() {
    var elements = getViewportElements();
    if (!elements.shell || !elements.wrapper) {
        return;
    }
    var width = elements.shell.offsetWidth;
    var height = elements.shell.offsetHeight;
    var availableWidth = Math.max(1, elements.wrapper.clientWidth);
    var widthPercent = Math.round(width / availableWidth * 100);
    $("#video-viewport-width-slider").val(Math.max(30, Math.min(100, widthPercent)));
    $("#video-viewport-height-slider").val(Math.max(
        videoViewportState.minHeight,
        Math.min(videoViewportState.maxHeight, height)
    ));
    $("#video-viewport-width-value").text(widthPercent + "%");
    $("#video-viewport-height-value").text(Math.round(height) + "px");
    $("#video-viewport-size").text(
        Math.round(width) + " 脳 " + Math.round(height) + "px"
    );
}

function setViewportSize(width, height) {
    var elements = getViewportElements();
    if (!elements.shell || !elements.wrapper) {
        return;
    }
    var maxWidth = Math.max(1, elements.wrapper.clientWidth);
    var minWidth = Math.min(videoViewportState.minWidth, maxWidth);
    var nextWidth = Math.max(minWidth, Math.min(maxWidth, Number(width)));
    var nextHeight = Math.max(
        videoViewportState.minHeight,
        Math.min(videoViewportState.maxHeight, Number(height))
    );
    elements.shell.style.width = Math.round(nextWidth) + "px";
    elements.shell.style.height = Math.round(nextHeight) + "px";
    elements.shell.classList.add("has-custom-size");
    updateViewportControls();
}

function captureVideoDisplaySize() {
    var elements = getViewportElements();
    if (!elements.shell || !elements.wrapper || !elements.video) {
        return;
    }
    var sourceWidth = elements.video.videoWidth;
    var sourceHeight = elements.video.videoHeight;
    if (!sourceWidth || !sourceHeight) {
        return;
    }
    var availableWidth = Math.max(1, elements.wrapper.clientWidth - 12);
    var availableHeight = Math.max(
        1,
        (videoViewportState.defaultViewportHeight || elements.shell.clientHeight) - 12
    );
    var containScale = Math.min(
        availableWidth / sourceWidth,
        availableHeight / sourceHeight
    );
    videoViewportState.baseVideoWidth = sourceWidth * containScale;
    videoViewportState.baseVideoHeight = sourceHeight * containScale;
    elements.video.style.width =
        Math.round(videoViewportState.baseVideoWidth) + "px";
    elements.video.style.height =
        Math.round(videoViewportState.baseVideoHeight) + "px";
}

function initializeVideoViewport() {
    var elements = getViewportElements();
    var handle = document.getElementById("video-resize-handle");
    if (!elements.shell || !elements.wrapper || !elements.video || !handle) {
        return;
    }

    videoViewportState.defaultViewportHeight = elements.shell.offsetHeight;
    updateViewportControls();
    elements.video.addEventListener("loadedmetadata", captureVideoDisplaySize);

    function beginResize(event, resizeWidth, resizeHeight) {
        event.preventDefault();
        var startX = event.clientX;
        var startY = event.clientY;
        var startWidth = elements.shell.offsetWidth;
        var startHeight = elements.shell.offsetHeight;
        elements.shell.classList.add("is-resizing");
        elements.shell.setPointerCapture(event.pointerId);

        function resize(pointerEvent) {
            setViewportSize(
                resizeWidth
                    ? startWidth + pointerEvent.clientX - startX
                    : startWidth,
                resizeHeight
                    ? startHeight + pointerEvent.clientY - startY
                    : startHeight
            );
        }

        function finish(pointerEvent) {
            elements.shell.classList.remove("is-resizing");
            if (elements.shell.hasPointerCapture(pointerEvent.pointerId)) {
                elements.shell.releasePointerCapture(pointerEvent.pointerId);
            }
            elements.shell.removeEventListener("pointermove", resize);
            elements.shell.removeEventListener("pointerup", finish);
            elements.shell.removeEventListener("pointercancel", finish);
        }

        elements.shell.addEventListener("pointermove", resize);
        elements.shell.addEventListener("pointerup", finish);
        elements.shell.addEventListener("pointercancel", finish);
    }

    handle.addEventListener("pointerdown", function(event) {
        beginResize(event, true, true);
    });

    elements.shell.addEventListener("pointerdown", function(event) {
        if (event.target === handle || handle.contains(event.target)) {
            return;
        }
        var bounds = elements.shell.getBoundingClientRect();
        var edgeSize = 14;
        var onRightEdge = event.clientX >= bounds.right - edgeSize;
        var onBottomEdge = event.clientY >= bounds.bottom - edgeSize;
        if (onRightEdge || onBottomEdge) {
            beginResize(event, onRightEdge, onBottomEdge);
        }
    });

    handle.addEventListener("keydown", function(event) {
        var delta = event.shiftKey ? 25 : 10;
        var width = elements.shell.offsetWidth;
        var height = elements.shell.offsetHeight;
        if (event.key === "ArrowRight") {
            width += delta;
        } else if (event.key === "ArrowLeft") {
            width -= delta;
        } else if (event.key === "ArrowDown") {
            height += delta;
        } else if (event.key === "ArrowUp") {
            height -= delta;
        } else {
            return;
        }
        event.preventDefault();
        setViewportSize(width, height);
    });

    $("#video-viewport-width-slider").on("input", function() {
        var percent = Number(this.value);
        setViewportSize(
            elements.wrapper.clientWidth * percent / 100,
            elements.shell.offsetHeight
        );
    });

    $("#video-viewport-height-slider").on("input", function() {
        setViewportSize(elements.shell.offsetWidth, Number(this.value));
    });

    $("#video-viewport-reset").on("click", function() {
        elements.shell.style.width = "100%";
        elements.shell.style.height = "";
        elements.shell.classList.remove("has-custom-size");
        $("#video-size-slider").val(100).trigger("input");
        window.requestAnimationFrame(function() {
            videoViewportState.defaultViewportHeight = elements.shell.offsetHeight;
            captureVideoDisplaySize();
            updateViewportControls();
        });
    });

    window.addEventListener("resize", function() {
        window.requestAnimationFrame(updateViewportControls);
    });
}

function postJson(url, body) {
    return fetch(url, {
        body: JSON.stringify(body),
        headers: {
            "Content-Type": "application/json"
        },
        method: "POST"
    }).then(function(response) {
        return response.text().then(function(text) {
            var payload = {};
            if (text) {
                try {
                    payload = JSON.parse(text);
                } catch (error) {
                    throw new Error(url + " 返回的不是 JSON: " + text.slice(0, 240));
                }
            }
            if (!response.ok || payload.code !== 0) {
                throw new Error(payload.msg || (url + " 请求失败: " + response.status));
            }
            return payload;
        });
    });
}

function isConversationPageActive() {
    return $("#conversation-page").hasClass("active");
}

function refreshConversationFocusMode() {
    var hasChoices = ssvepState.targets.length > 0;
    if (choiceDisplayMode) {
        $("body").addClass("choice-selection-mode");
        if (hasChoices && ssvepState.enabled && !ssvepState.rafId) {
            startSsvepFlicker();
        } else if (!hasChoices) {
            stopSsvepFlicker();
        }
        return;
    }
    // 选项只在「选项分屏」页展示：对话页保持人物全屏，不叠加选项层
    var showChoiceOverlay = false;

    $("body")
        .toggleClass("choice-selection-mode", showChoiceOverlay);

    // 选项分屏页：SSVEP 开启且已有选项时让刺激块闪烁
    var onChoicesPage = $("#choices-page").hasClass("active");
    $("#choices-page").toggleClass("choices-flicker", onChoicesPage);

    if (onChoicesPage && hasChoices && ssvepState.enabled) {
        if (!ssvepState.rafId) {
            startSsvepFlicker();
        }
    } else if (ssvepState.rafId) {
        stopSsvepFlicker();
    }
}

function publishChoiceDisplaySession(sessionId) {
    if (!choiceDisplayMode && sessionId && sessionId !== "0") {
        localStorage.setItem("livetalking.choiceDisplaySession", JSON.stringify({
            sessionid: sessionId,
            updatedAt: Date.now()
        }));
    }
}

function publishChoiceDisplayState(payload) {
    if (choiceDisplayMode || !payload || !payload.current) {
        return;
    }
    try {
        localStorage.setItem("livetalking.choiceDisplayState", JSON.stringify({
            sessionid: String(document.getElementById("sessionid").value || "0"),
            payload: payload,
            updatedAt: Date.now()
        }));
    } catch (error) {
        console.warn("Unable to share choice display state", error);
    }
}

function adoptChoiceDisplaySession(sessionId) {
    if (!choiceDisplayMode || !sessionId || sessionId === "0") {
        return;
    }
    document.getElementById("sessionid").value = sessionId;
    choiceState.dialogStarted = true;
    setSsvepEnabled(true);
    var sharedState = localStorage.getItem("livetalking.choiceDisplayState");
    if (sharedState) {
        try {
            var stateMessage = JSON.parse(sharedState);
            if (String(stateMessage.sessionid) === String(sessionId) && stateMessage.payload) {
                renderChoiceState(stateMessage.payload);
            }
        } catch (error) {
            console.warn("Invalid choice display state", error);
        }
    }
    startChoiceRemotePolling();
}

function launchChoiceDisplayWindow(existingWindow) {
    var url = new URL(window.location.href);
    url.searchParams.set("display", "choices");
    choiceDisplayWindow = existingWindow || window.open(
        url.toString(),
        "liveTalkingChoiceDisplay",
        "popup=yes,resizable=yes,scrollbars=no,width=1440,height=900,left=80,top=60"
    );
    if (!choiceDisplayWindow) {
        $("#choice-note").text("浏览器阻止了分屏窗口，请允许弹出窗口后重试。");
        return;
    }
    if (existingWindow) {
        choiceDisplayWindow.location.href = url.toString();
    }
    $("body").addClass("choice-display-host");
    refreshConversationFocusMode();
}

function openChoiceDisplay() {
    if (choiceDisplayMode) {
        return;
    }
    if (!ensureSessionReady()) {
        alert("请先连接数字人，再打开分屏窗口。");
        return;
    }
    var popup = window.open(
        "about:blank",
        "liveTalkingChoiceDisplay",
        "popup=yes,resizable=yes,scrollbars=no,width=1440,height=900,left=80,top=60"
    );
    if (!popup) {
        $("#choice-note").text("浏览器阻止了分屏窗口，请允许弹出窗口后重试。");
        return;
    }
    if (choiceState.initialized) {
        launchChoiceDisplayWindow(popup);
        return;
    }
    requestChoiceInit({ speakGreeting: false }).then(function(ok) {
        if (ok) {
            launchChoiceDisplayWindow(popup);
        } else if (!popup.closed) {
            popup.close();
        }
    });
}

function formatFrequency(value) {
    return Number(value).toFixed(value % 1 === 0 ? 0 : 1) + "Hz";
}

function getChoiceFrequency(choice, index) {
    var ssvep = choice.ssvep || {};
    var configured = ssvep.frequency || choice.ssvep_frequency;
    var frequency = Number(configured);
    if (isFinite(frequency) && frequency > 0) {
        return frequency;
    }
    return ssvepState.defaultFrequencies[index % ssvepState.defaultFrequencies.length];
}

function getChoicePhase(choice) {
    var ssvep = choice.ssvep || {};
    var configured = ssvep.phase || choice.ssvep_phase;
    var phase = Number(configured);
    if (isFinite(phase)) {
        return phase;
    }
    return ssvepState.defaultPhases[0];
}

function ssvepIntensity(frequency, phase, elapsedSeconds, phaseAligned) {
    var angle = 2 * Math.PI * frequency * elapsedSeconds + phase * Math.PI;
    return 0.55 + 0.45 * (phaseAligned ? Math.cos(angle) : Math.sin(angle));
}

function estimateRefreshRate(sampleFrames) {
    sampleFrames = sampleFrames || 90;
    if (!window.requestAnimationFrame) {
        return Promise.resolve(60);
    }

    return new Promise(function(resolve) {
        var times = [];

        function step(now) {
            times.push(now);
            if (times.length < sampleFrames) {
                window.requestAnimationFrame(step);
                return;
            }

            var intervals = [];
            for (var i = 1; i < times.length; i += 1) {
                intervals.push(times[i] - times[i - 1]);
            }
            intervals.sort(function(a, b) {
                return a - b;
            });

            var median = intervals[Math.floor(intervals.length / 2)] || 16.6667;
            var fps = Math.round(1000 / median);
            if (!isFinite(fps) || fps < 30 || fps > 240) {
                fps = 60;
            }
            resolve(fps);
        }

        window.requestAnimationFrame(step);
    });
}

function updateSsvepStatus() {
    var status = $("#ssvep-status");
    if (!status.length) {
        return;
    }

    if (!ssvepState.enabled) {
        status.text("SSVEP is off.");
        return;
    }

    if (!ssvepState.targets.length) {
        status.text("SSVEP is on. Waiting for choices." + (ssvepState.originalColor ? " Original colors enabled." : ""));
        return;
    }

    status.text("SSVEP on, FPS " + Math.round(ssvepState.actualFps || 60) + ": " + ssvepState.targets.map(function(target, index) {
        return "option " + (index + 1) + " " + formatFrequency(target.frequency);
    }).join("; "));
}

function resetSsvepButtonVisuals() {
    $("#choice-options .choice-btn")
        .removeClass("ssvep-locked")
        .css({
            backgroundColor: "",
            borderColor: "",
            boxShadow: "",
            color: "",
            filter: ""
        });
    $("#choice-options .ssvep-stimulus").css({
        backgroundColor: "",
        borderColor: ""
    });
}

function stopSsvepFlicker() {
    if (ssvepTrials) ssvepTrials.reset();
    if (ssvepState.rafId !== null && window.cancelAnimationFrame) {
        window.cancelAnimationFrame(ssvepState.rafId);
        ssvepState.rafId = null;
    }
    $("#choice-options").removeClass("ssvep-enabled ssvep-original-color");
    resetSsvepButtonVisuals();
}

function startSsvepFlicker() {
    stopSsvepFlicker();
    if (!ssvepState.enabled || !ssvepState.targets.length || !window.requestAnimationFrame) {
        updateSsvepStatus();
        return;
    }

    $("#choice-options")
        .addClass("ssvep-enabled")
        .toggleClass("ssvep-original-color", ssvepState.originalColor);
    function tick(now) {
        var phaseAligned = Boolean(ssvepTrials && ssvepTrials.config);
        var elapsedSeconds;
        if (phaseAligned) {
            var popupOpen = !choiceDisplayMode && choiceDisplayWindow && !choiceDisplayWindow.closed;
            var ready = !document.hidden && !popupOpen && ssvepState.refreshReady &&
                ssvepState.targets.length === 3;
            elapsedSeconds = ssvepTrials.frame(now, ready, function(token, sequence, onset) {
                return {
                    token: token,
                    sessionid: String(document.getElementById("sessionid").value),
                    trial_id: performance.timeOrigin + "-" + sequence,
                    state_version: choiceState.stateVersion,
                    playback_id: choiceState.playbackId,
                    onset_unix_ms: performance.timeOrigin + onset,
                    choice_ids: ssvepState.targets.map(function(target) { return target.choiceId; }),
                    plan: {
                        actual_freqs: ssvepState.targets.map(function(target) { return target.frequency; }),
                        actual_phases_rad: ssvepState.targets.map(function(target) { return target.phase * Math.PI; }),
                        refresh_hz: ssvepState.actualFps
                    }
                };
            });
        } else {
            if (ssvepState.startTime === null) ssvepState.startTime = now;
            elapsedSeconds = (now - ssvepState.startTime) / 1000;
        }
        ssvepState.targets.forEach(function(target) {
            if (!target.element) return;
            target.element.style.filter = elapsedSeconds === null ? "" : "brightness(" +
                ssvepIntensity(target.frequency, target.phase || 0, elapsedSeconds, phaseAligned) + ")";
        });
        ssvepState.rafId = window.requestAnimationFrame(tick);
    }

    ssvepState.rafId = window.requestAnimationFrame(tick);
    updateSsvepStatus();
}

function setSsvepOriginalColor(enabled) {
    ssvepState.originalColor = Boolean(enabled);
    $("#ssvep-original-color-toggle").prop("checked", ssvepState.originalColor);
    $("#choice-options").toggleClass("ssvep-original-color", ssvepState.enabled && ssvepState.originalColor);
    updateSsvepStatus();
}

function setSsvepEnabled(enabled) {
    ssvepState.enabled = Boolean(enabled);
    $("#ssvep-toggle").prop("checked", ssvepState.enabled);
    $("#ssvep-toggle-mirror").prop("checked", ssvepState.enabled);
    $("#ssvep-flash-btn").text(ssvepState.enabled ? "关闭闪烁" : "开启闪烁");
    if (ssvepState.enabled) {
        ssvepState.refreshReady = false;
        startSsvepFlicker();
        refreshConversationFocusMode();
        estimateRefreshRate(90).then(function(fps) {
            if (!ssvepState.enabled) {
                return;
            }
            ssvepState.actualFps = fps;
            ssvepState.refreshReady = true;
            updateSsvepStatus();
        });
    } else {
        stopSsvepFlicker();
        ssvepState.startTime = null;
        updateSsvepStatus();
        refreshConversationFocusMode();
    }
}

function selectChoiceBySsvepTarget(targetIndex) {
    var index = Number(targetIndex);
    if (!isFinite(index)) {
        return false;
    }

    if (index >= 1) {
        index -= 1;
    }

    var target = ssvepState.targets[index];
    if (!target) {
        return false;
    }

    $(target.element).addClass("ssvep-locked");
    requestChoiceSelect(target.choiceId);
    return true;
}

var choicePollController = null;
var choicePollTimer = null;
var choiceRenderRevision = 0;
var choiceRenderedKey = "";

function choiceStateKey(payload) {
    return JSON.stringify([
        payload.graph_id || payload.tree_id,
        payload.state_version, payload.playback_id,
        payload.current, payload.path, payload.choices
    ]);
}

function stopChoiceRemotePolling() {
    if (ssvepTrials) ssvepTrials.configure(null);
    if (choicePollTimer !== null) {
        clearTimeout(choicePollTimer);
        choicePollTimer = null;
    }
    if (choicePollController) {
        choicePollController.abort();
        choicePollController = null;
    }
}

function startChoiceRemotePolling() {
    stopChoiceRemotePolling();

    var sid = String(document.getElementById("sessionid").value || "0");
    if (sid === "0") return;
    var controller = new AbortController();
    choicePollController = controller;

    async function poll() {
        var revision = choiceRenderRevision;
        try {
            var response = await fetch("/choice/state", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ sessionid: sid }),
                signal: controller.signal
            });
            if (!response.ok) throw new Error("HTTP " + response.status);
            var payload = await response.json();
            if (controller.signal.aborted ||
                String(document.getElementById("sessionid").value) !== sid ||
                revision !== choiceRenderRevision) return;
            if (payload.code === 0 && payload.data) {
                if (ssvepTrials) ssvepTrials.configure(payload.data.ssvep_trial || null);
                if (payload.data.current && choiceStateKey(payload.data) !== choiceRenderedKey) {
                    renderChoiceState(payload.data);
                }
            }
        } catch (error) {
            if (!controller.signal.aborted) {
                console.warn("Choice state polling failed; retrying:", error);
            }
        } finally {
            if (!controller.signal.aborted) {
                choicePollTimer = setTimeout(poll, 500);
            }
        }
    }
    poll();
}

function renderChoiceState(payload) {
    choiceRenderRevision += 1;
    choiceRenderedKey = payload ? choiceStateKey(payload) : "";
    stopSsvepFlicker();
    ssvepState.targets = [];

    if (!payload || !payload.current) {
        $("#choice-answer").text("No choice state is available.");
        $("#choice-path").text("Path: not initialized");
        $("#choice-options").empty();
        updateSsvepStatus();
        refreshConversationFocusMode();
        return;
    }

    choiceState.initialized = true;
    choiceState.current = payload.current;
    choiceState.path = payload.path || [];
    choiceState.treeId = payload.graph_id || payload.tree_id || choiceState.treeId;
    choiceState.stateVersion = Number(payload.state_version || choiceState.stateVersion || 0);
    choiceState.playbackId = payload.playback_id ?? 0;
    publishChoiceDisplayState(payload);

    var currentText = payload.current.display_text || payload.current.answer_text || "";
    $("#choice-answer").text(currentText);
    $("#choice-story-text").text(payload.mode === "story" ? currentText : "").toggle(payload.mode === "story");
    $("#choice-path").text(payload.mode === "story"
        ? "第 " + Math.min(payload.current.round || 1, 5) + " / 5 轮"
        : "Path: " + (choiceState.path.length ? choiceState.path.join(" > ") : "root"));
    var cache = payload.cache || {};
    if (payload.mode === "story") {
        $("#choice-note").text(payload.current.ending_title
            ? "剧情结束 · " + payload.current.ending_title
            : "请选择下方选项，推进剧情");
    } else if (cache.hit) {
        $("#choice-note").text("Media cache hit (" + (cache.level || "cache") + "). Playing.");
    } else if (payload.current.audio_cache_hit) {
        $("#choice-note").text("Audio cache hit.");
    } else {
        $("#choice-note").text("Choice node updated.");
    }
    $("#choice-note-mirror").text($("#choice-note").text());

    var container = $("#choice-options");
    container.empty();
    (payload.choices || payload.current.choices || []).forEach(function(choice, index) {
        var frequency = getChoiceFrequency(choice, index);
        var phase = getChoicePhase(choice);
        var button = $(
            '<button type="button" class="choice-btn ssvep-choice" data-choice-id="' + escapeHtml(choice.choice_id) + '" data-ssvep-index="' + index + '">' +
                '<span class="choice-label">' +
                    '<span class="choice-text">' +
                        '<span class="choice-number">' + (index + 1) + "</span>" +
                        escapeHtml(choice.choice_text) +
                    "</span>" +
                    '<span class="choice-ssvep-side">' +
                        '<span class="ssvep-frequency-badge">' + formatFrequency(frequency) + "</span>" +
                        '<span class="ssvep-stimulus" aria-hidden="true"></span>' +
                    "</span>" +
                "</span>" +
            "</button>"
        );
        container.append(button);
        ssvepState.targets.push({
            index: index,
            choiceId: choice.choice_id,
            frequency: frequency,
            phase: phase,
            element: button[0],
            stimulus: button.find(".ssvep-stimulus")[0]
        });
    });

    if (choiceState.dialogStarted && ssvepState.targets.length && !ssvepState.enabled) {
        setSsvepEnabled(true);
    } else if (ssvepState.enabled) {
        refreshConversationFocusMode();
    } else {
        updateSsvepStatus();
        refreshConversationFocusMode();
    }
}

function requestChoiceInit(options) {
    options = options || {};
    if (!ensureSessionReady()) {
        alert("请先连接数字人，再进入选项分屏。");
        return Promise.resolve(false);
    }

    choiceState.dialogStarted = true;
    refreshConversationFocusMode();
    return fetch("/choice/init", {
        body: JSON.stringify({
            sessionid: String(document.getElementById("sessionid").value),
            graph_id: choiceState.treeId,
            speak_greeting: options.speakGreeting !== false
        }),
        headers: {
            "Content-Type": "application/json"
        },
        method: "POST"
    }).then(function(response) {
        return response.json();
    }).then(function(payload) {
        if (payload.code !== 0) {
            throw new Error(payload.msg || "choice init failed");
        }
        renderChoiceState(payload.data);
        return true;
    }).catch(function(error) {
        console.error(error);
        choiceState.dialogStarted = false;
        refreshConversationFocusMode();
        $("#choice-note").text("选项对话初始化失败：" + error.message);
        $("#choice-note-mirror").text("选项对话初始化失败：" + error.message);
        return false;
    });
}

function openChoicesPage() {
    if (!ensureSessionReady()) {
        alert("请先连接数字人，再进入选项分屏。");
        return;
    }
    if (choiceState.initialized) {
        switchPage("choices");
        return;
    }
    requestChoiceInit().then(function(ok) {
        if (ok) {
            switchPage("choices");
        }
    });
}

function startConversation() {
    if (!ensureSessionReady()) {
        start({ fullscreen: true, speakGreeting: true });
        return;
    }
    requestChoiceInit({ speakGreeting: true }).then(function(ok) {
        if (ok) {
            switchPage("conversation", { fullscreen: true });
        }
    });
}

function requestChoiceReset() {
    if (!ensureSessionReady()) {
        alert("Please start the connection first.");
        return Promise.resolve();
    }

    choiceState.dialogStarted = true;
    refreshConversationFocusMode();
    return fetch("/choice/reset", {
        body: JSON.stringify({
            sessionid: String(document.getElementById("sessionid").value)
        }),
        headers: {
            "Content-Type": "application/json"
        },
        method: "POST"
    }).then(function(response) {
        return response.json();
    }).then(function(payload) {
        if (payload.code !== 0) {
            throw new Error(payload.msg || "choice reset failed");
        }
        renderChoiceState(payload.data);
    }).catch(function(error) {
        console.error(error);
        choiceState.dialogStarted = false;
        refreshConversationFocusMode();
        $("#choice-note").text("重新开始失败：" + error.message);
    });
}

function requestChoiceSelect(choiceId) {
    if (!ensureSessionReady()) {
        alert("Please start the connection first.");
        return;
    }

    if (ssvepTrials) ssvepTrials.reset();

    var selectedButton = $('#choice-options .choice-btn[data-choice-id="' + choiceId + '"]');
    var selectedLabel = selectedButton.find(".choice-text").text().trim() || selectedButton.text().trim();
    $("#choice-options .choice-btn").prop("disabled", true);
    choiceState.dialogStarted = true;
    refreshConversationFocusMode();
    fetch("/choice/select", {
        body: JSON.stringify({
            sessionid: String(document.getElementById("sessionid").value),
            choice_id: choiceId,
            interrupt: true,
            expected_state_version: choiceState.stateVersion
        }),
        headers: {
            "Content-Type": "application/json"
        },
        method: "POST"
    }).then(function(response) {
        return response.json();
    }).then(function(payload) {
        if (payload.code !== 0) {
            if (payload.code === 409 && payload.data) {
                renderChoiceState(payload.data);
            }
            throw new Error(payload.msg || "choice select failed");
        }
        renderChoiceState(payload.data);
        if (selectedLabel) {
            addChatMessage("选择了：" + selectedLabel, "user");
        }
    }).catch(function(error) {
        console.error(error);
        refreshConversationFocusMode();
        $("#choice-note").text("Choice switch failed: " + error.message);
    }).finally(function() {
        $("#choice-options .choice-btn").prop("disabled", false);
    });
}

function switchPage(page, options) {
    options = options || {};
    var target = {
        games: "#game-select-page",
        selection: "#avatar-selection-page",
        conversation: "#conversation-page",
        stage: "#conversation-page",
        choices: "#choices-page",
        console: "#console-page"
    }[page] || "#avatar-selection-page";
    if (gameState.id === "age" && target !== "#game-select-page" && !isSelfDialogueReady()) {
        target = "#avatar-selection-page";
    }
    if (target !== "#avatar-selection-page" && $("#camera-capture-panel").hasClass("active")) {
        closeCameraCapture();
    }
    if (target === "#game-select-page" && gameState.id === "age") {
        if (pc || ensureSessionReady()) {
            stop();
        }
        cancelUnclaimedCapture();
    }
    $(".page-panel").removeClass("active");
    $(target).addClass("active");
    if (target === "#avatar-selection-page" && gameState.id === "age") {
        $("#avatar-selection-page").addClass("photo-only-mode");
        if (!$("#camera-capture-panel").hasClass("active")) {
            openCameraCapture();
        }
    }
    $("body").toggleClass("stage-mode",
        target === "#choices-page" || (target === "#conversation-page" && !!options.fullscreen));
    if (target === "#conversation-page") {
        refreshDurationState();
    }
    $(".hero-nav-btn").removeClass("active");
    $("#nav-btn-" + (target === "#game-select-page" ? "games" : target === "#choices-page" ? "choices" : target === "#console-page" ? "console" : "stage"))
        .addClass("active");
    refreshConversationFocusMode();
}

/* 进入对话页时，画面上还有人像就直接开始连接（按钮全在控制台页） */
function enterConversation() {
    switchPage("conversation");
}

function syncMirrorControls() {
    var enabled = !!ssvepState.enabled;
    $("#ssvep-toggle").prop("checked", enabled);
    $("#ssvep-toggle-mirror").prop("checked", enabled);
    var note = $("#choice-note").text() || $("#choice-note-mirror").text();
    if (note) {
        $("#choice-note-mirror").text(note);
    }
}

function bindImageFallback($images) {
    $images.each(function() {
        var image = this;
        image.onerror = function() {
            var fallback = image.getAttribute("data-fallback");
            if (fallback && image.src !== fallback) {
                image.src = fallback;
            }
        };
    });
}

function updateSelectedAvatarDisplay() {
    ensureCurrentAvatar();
    if (!currentAvatar) {
        return;
    }

    var avatarName = isSelfDialogueReady() ? cameraState.captureAge + " 岁的自己" : currentAvatar.name;
    $("#selection-note").text("Current avatar: " + avatarName);
    $("#console-avatar-note").text("当前角色：" + avatarName);
    $("#conversation-avatar-note").text("当前角色：" + avatarName);
    $("#selected-avatar-name").text(avatarName);
    $("#selected-avatar-description").text(currentAvatar.description);
    $("#side-avatar-name").text(avatarName);
    $("#selected-avatar-image")
        .attr("src", currentAvatar.image || currentAvatar.placeholder)
        .attr("data-fallback", currentAvatar.placeholder)
        .attr("alt", avatarName);
    $("#video").attr(
        "poster",
        currentAvatar.image || currentAvatar.placeholder
    );
    bindImageFallback($("#selected-avatar-image"));
    $("#chat-welcome-message").text("System: current avatar is " + currentAvatar.name + ". Start the connection to begin.");
    $("#conversation-page").toggleClass(
        "camera-offline-mode",
        isCameraAvatar(currentAvatar)
    );
    if (isCameraAvatar(currentAvatar)) {
        $("#choice-note").text("Camera avatar mode uses cached audio for choice dialog.");
    }
}

function setCurrentAvatar(avatarId) {
    var nextAvatar = getAvatarById(avatarId);
    if (!nextAvatar || !nextAvatar.available) {
        return;
    }

    currentAvatar = nextAvatar;
    try {
        localStorage.setItem("livetalking.avatarId", currentAvatar.id);
    } catch (error) {
        console.warn("Unable to share avatar selection", error);
    }
    $(".avatar-card").removeClass("selected");
    $('.avatar-card[data-avatar-id="' + currentAvatar.id + '"]').addClass("selected");
    $("#enter-chat-btn").prop("disabled", false);
    updateSelectedAvatarDisplay();
}

function renderAvatarCards() {
    var container = $("#avatar-grid");
    container.empty();

    var cameraAvatar = avatarCatalog.find(isCameraAvatar);
    var regularAvatars = avatarCatalog.filter(function(avatar) {
        return !avatar.cameraCapture;
    });
    var historicalNames = [
        "霍去病", "祖逖", "陶渊明", "谢灵运", "高欢", "韦孝宽",
        "徐德言", "乐昌公主", "李世民", "唐太宗李世民", "武则天", "李白", "杜甫"
    ];
    var visibleAvatars = regularAvatars;
    if (!gameState.id) {
        visibleAvatars = regularAvatars.slice(0, 2);
    } else if (gameState.id === "age") {
        visibleAvatars = [];
    } else if (gameState.id === "dynasty") {
        visibleAvatars = regularAvatars.filter(function(avatar) {
            return historicalNames.some(function(name) {
                return avatar.name === name || avatar.name.indexOf(name) >= 0 || name.indexOf(avatar.name) >= 0;
            }) || avatar.historyAvatar === true;
        });
    }
    if (cameraAvatar && gameState.id !== "dynasty") {
        visibleAvatars.push(cameraAvatar);
    }

    visibleAvatars.forEach(function(avatar) {
        var imageSource = avatar.image || avatar.placeholder;
        var disabled = avatar.available ? "" : " disabled aria-disabled=\"true\"";
        var isPhotoCard = avatar.cameraCapture;
        var photoTitle = gameState.id === "age" ? "自拍或上传图片" : "选择图片";
        var photoDescription = gameState.id === "age"
            ? "可以使用摄像头自拍，也可以从本地选择一张真人照片。"
            : "从本地选择一张真人照片，作为本次对话的人物。";
        var description = isPhotoCard
            ? photoDescription
            : (avatar.available ? avatar.description : (avatar.reason || "角色资源尚未就绪"));
        var title = isPhotoCard ? photoTitle : avatar.name;
        var card = $(
            '<button class="avatar-card text-start" type="button" data-avatar-id="' + escapeHtml(avatar.id) + '"' + disabled + '>' +
                '<div class="avatar-preview">' +
                    '<img src="' + escapeHtml(imageSource) + '" alt="' + escapeHtml(title) + '" data-fallback="' + escapeHtml(avatar.placeholder) + '">' +
                    '<span class="avatar-check" aria-hidden="true"><i class="bi bi-check-lg"></i></span>' +
                "</div>" +
                '<div class="avatar-card-body">' +
                    '<div class="avatar-card-title">' +
                        "<h3>" + escapeHtml(title) + "</h3>" +
                        '<span class="avatar-tag">' + escapeHtml(avatar.badge) + "</span>" +
                    "</div>" +
                    "<p>" + escapeHtml(description) + "</p>" +
                "</div>" +
            "</button>"
        );
        container.append(card);
    });

    bindImageFallback(container.find("img[data-fallback]"));
    if (currentAvatar) {
        $('.avatar-card[data-avatar-id="' + currentAvatar.id + '"]').addClass("selected");
        updateSelectedAvatarDisplay();
    }
}

function loadAvatarCatalog() {
    return fetch("/api/avatars")
        .then(function(response) {
            return response.text().then(function(text) {
                var payload;
                try {
                    payload = JSON.parse(text);
                } catch (error) {
                    throw new Error("角色列表接口返回的不是 JSON: " + text.slice(0, 240));
                }

                if (!response.ok || payload.code !== 0) {
                    throw new Error(payload.msg || ("角色列表接口请求失败: " + response.status));
                }

                return payload.data || {};
            });
        })
        .then(function(data) {
            var avatars = Array.isArray(data.avatars) ? data.avatars : [];
            avatarCatalog = normalizeAvatarCatalog(avatars);
            try {
                var sharedAvatarId = localStorage.getItem("livetalking.avatarId");
                var sharedAvatar = getAvatarById(sharedAvatarId);
                if (sharedAvatar && sharedAvatar.available) {
                    currentAvatar = sharedAvatar;
                }
            } catch (error) {
                console.warn("Unable to restore shared avatar selection", error);
            }
            renderAvatarCards();

            if (avatarCatalog.length === 0) {
                $("#selection-note").text("No available avatars found.");
            }
        })
        .catch(function(error) {
            console.error(error);
            $("#selection-note").text("Avatar list failed to load.");
            addChatMessage("Avatar list failed to load: " + error.message, "system");
        });
}

function clearRemoteMedia() {
    ["video", "audio"].forEach(function(elementId) {
        var element = document.getElementById(elementId);
        if (element) {
            element.srcObject = null;
        }
    });
}

function closeServerSession(sessionid, beacon) {
    if (!sessionid || sessionid === "0") {
        return;
    }
    var body = JSON.stringify({ sessionid: sessionid });
    if (beacon && navigator.sendBeacon) {
        navigator.sendBeacon(
            "/api/session/close",
            new Blob([body], { type: "application/json" })
        );
        return;
    }
    fetch("/api/session/close", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: body,
        keepalive: true
    }).catch(function() {});
}

function negotiate(connection, avatarId, options) {
    options = options || {};
    connection.addTransceiver("video", { direction: "recvonly" });
    connection.addTransceiver("audio", { direction: "recvonly" });

    return connection.createOffer()
        .then(function(offer) {
            return connection.setLocalDescription(offer);
        })
        .then(function() {
            return new Promise(function(resolve) {
                if (connection.iceGatheringState === "complete") {
                    resolve();
                } else {
                    var checkState = function() {
                        if (connection.iceGatheringState === "complete") {
                            connection.removeEventListener("icegatheringstatechange", checkState);
                            resolve();
                        }
                    };
                    connection.addEventListener("icegatheringstatechange", checkState);
                }
            });
        })
        .then(function() {
            if (pc !== connection) {
                throw new Error("Connection was cancelled.");
            }
            var offer = connection.localDescription;
            var offerPayload = {
                    sdp: offer.sdp,
                    type: offer.type,
                    avatar: avatarId,
                    llm_enabled: llmState.enabled,
                    llm_provider: llmState.provider,
                    llm_model: llmState.model
            };
            if (avatarId === "avatarforcing_camera") {
                offerPayload.capture_id = cameraState.captureId;
            }
            return fetch("/offer", {
                body: JSON.stringify(offerPayload),
                headers: {
                    "Content-Type": "application/json"
                },
                method: "POST"
            });
        })
        .then(function(response) {
            return response.text().then(function(text) {
                var payload;
                try {
                    payload = JSON.parse(text);
                } catch (error) {
                    throw new Error("/offer 返回缺少必需字段: " + text.slice(0, 240));
                }

                if (!response.ok) {
                    throw new Error(payload.msg || ("创建会话失败: " + response.status));
                }

                if (!payload.sdp || !payload.type || !payload.sessionid) {
                    throw new Error("/offer 返回缺少必需字段: " + text.slice(0, 240));
                }

                return payload;
            });
        })
        .then(function(answer) {
            if (pc !== connection) {
                connection.close();
                return;
            }
            if (answer.avatar && answer.avatar !== avatarId) {
                throw new Error(
                    "服务端角色不一致：请求 " + avatarId + "，返回 " + answer.avatar
                );
            }
            document.getElementById("sessionid").value = answer.sessionid;
            publishChoiceDisplaySession(String(answer.sessionid));
            return connection.setRemoteDescription(answer).then(function() {
                if (pc === connection) {
                    startChoiceRemotePolling();
                    if (options.speakGreeting) {
                        return requestChoiceInit({ speakGreeting: true });
                    }
                }
            });
        })
        .catch(function(error) {
            if (pc !== connection) {
                return;
            }
            connection.close();
            pc = null;
            clearRemoteMedia();
            updateConnectionStatus("disconnected");
            $("#stop").hide();
            $("#start").show();
            if (avatarId === "avatarforcing_camera" && ["capture_expired", "capture_not_found"].includes(error.message)) {
                cancelUnclaimedCapture();
                switchPage("selection");
                if (gameState.id !== "age") {
                    openCameraCapture();
                }
                setCameraStatus("人像已过期，请重新拍摄或上传。", true);
                return;
            }
            switchPage("console");
            alert(error.message || String(error));
        });
}

function start(options) {
    options = options || {};
    if (gameState.id === "age" && !isSelfDialogueReady()) {
        switchPage("selection");
        return;
    }
    if (!currentAvatar) {
        alert("Please choose an avatar first.");
        return;
    }
    if (isCameraAvatar(currentAvatar) && !cameraState.captureId) {
        switchPage("selection");
        openCameraCapture();
        return;
    }

    var config = {
        sdpSemantics: "unified-plan"
    };

    if (document.getElementById("use-stun").checked) {
        config.iceServers = [{ urls: ["stun:stun.l.google.com:19302"] }];
    }

    var staleSessionId = String(document.getElementById("sessionid").value || "0");
    if (staleSessionId && staleSessionId !== "0") {
        // 上一次连接可能没关干净（刷新页面/直接重连），先把服务端会话释放掉
        closeServerSession(staleSessionId, false);
        document.getElementById("sessionid").value = "0";
    }

    stopChoiceRemotePolling();
    if (pc) {
        pc.close();
        pc = null;
    }
    clearRemoteMedia();
    var connection = new RTCPeerConnection(config);
    var avatarId = currentAvatar.id;
    pc = connection;

    connection.addEventListener("track", function(evt) {
        if (pc !== connection) {
            return;
        }
        if (evt.track.kind === "video") {
            document.getElementById("video").srcObject = evt.streams[0];
        } else {
            document.getElementById("audio").srcObject = evt.streams[0];
        }
    });

    connection.addEventListener("connectionstatechange", function() {
        if (pc !== connection) {
            return;
        }
        if (connection.connectionState === "connected") {
            updateConnectionStatus("connected");
        } else if (connection.connectionState === "connecting") {
            updateConnectionStatus("connecting");
        } else if (["failed", "closed", "disconnected"].indexOf(connection.connectionState) >= 0) {
            updateConnectionStatus("disconnected");
        }
    });

    document.getElementById("start").style.display = "none";
    document.getElementById("stop").style.display = "inline-block";
    updateConnectionStatus("connecting");
    switchPage("conversation", { fullscreen: options.fullscreen !== false });
    negotiate(connection, avatarId, options);
}

function stop() {
    stopChoiceRemotePolling();

    var wasConnected = ensureSessionReady();
    var serverSessionId = String(document.getElementById("sessionid").value || "0");
    stopSsvepFlicker();
    ssvepState.targets = [];
    document.getElementById("stop").style.display = "none";
    document.getElementById("start").style.display = "inline-block";
    document.getElementById("sessionid").value = "0";
    updateConnectionStatus("disconnected");
    choiceState.initialized = false;
    choiceState.dialogStarted = false;
    choiceState.current = null;
    choiceState.path = [];
    choiceState.stateVersion = 0;
    choiceState.playbackId = 0;
    $("#choice-answer").text("Start the connection, then start the choice dialog here.");
    $("#choice-path").text("Path: not initialized");
    $("#choice-options").empty();
    $("#choice-note").text("Choice text and options will be prepared first.");
    updateSsvepStatus();
    refreshConversationFocusMode();

    var connection = pc;
    pc = null;
    clearRemoteMedia();
    if (connection) {
        connection.close();
    }
    closeServerSession(serverSessionId, false);
    if (wasConnected && isCameraAvatar(currentAvatar)) {
        cameraState.captureId = null;
        cancelUnclaimedCapture();
    }
}

window.onunload = function() {
    if (choiceDisplayMode) {
        return;
    }
    stopCameraTracks();
    closeServerSession(
        String(document.getElementById("sessionid").value || "0"),
        true
    );
    if (pc) {
        pc.close();
        pc = null;
    }
};

window.onbeforeunload = function(e) {
    if (choiceDisplayMode) {
        return;
    }
    if (pc) {
        pc.close();
        pc = null;
    }
    e = e || window.event;
    if (e) {
        e.returnValue = "确定离开当前页面吗？";
    }
    return "确定离开当前页面吗？";
};

window.addEventListener("message", function(event) {
    var data = event.data || {};
    if (choiceDisplayMode || data.type !== "livetalking-display-nav") {
        return;
    }
    if (data.page === "console") {
        switchPage("console");
    } else if (data.page === "conversation") {
        switchPage("conversation", { fullscreen: true });
    }
});

$(document).ready(function() {
    if (choiceDisplayMode) {
        $("body").addClass("choice-display-page choice-selection-mode");
        switchPage("choices");
        var stored = localStorage.getItem("livetalking.choiceDisplaySession");
        if (stored) {
            try {
                adoptChoiceDisplaySession(JSON.parse(stored).sessionid);
            } catch (error) {
                console.warn("Invalid choice display session state", error);
            }
        }
        window.addEventListener("storage", function(event) {
            if (event.key === "livetalking.connectionStatus" && event.newValue) {
                updateConnectionStatus(event.newValue);
                return;
            }
            if (event.key === "livetalking.avatarId" && event.newValue) {
                var sharedAvatar = getAvatarById(event.newValue);
                if (sharedAvatar) {
                    currentAvatar = sharedAvatar;
                    updateSelectedAvatarDisplay();
                }
                return;
            }
            if (event.key === "livetalking.choiceDisplayState" && event.newValue) {
                try {
                    var stateMessage = JSON.parse(event.newValue);
                    var activeSession = String(document.getElementById("sessionid").value || "0");
                    if (choiceDisplayMode && String(stateMessage.sessionid) === activeSession) {
                        renderChoiceState(stateMessage.payload);
                    }
                } catch (error) {
                    console.warn("Invalid choice display state update", error);
                }
                return;
            }
            if (event.key !== "livetalking.choiceDisplaySession" || !event.newValue) {
                return;
            }
            try {
                adoptChoiceDisplaySession(JSON.parse(event.newValue).sessionid);
            } catch (error) {
                console.warn("Invalid choice display session update", error);
            }
        });
    }
    updateConnectionStatus("disconnected");
    if (choiceDisplayMode) {
        var sharedStatus = localStorage.getItem("livetalking.connectionStatus");
        if (sharedStatus) {
            updateConnectionStatus(sharedStatus);
        }
    }
    loadAvatarCatalog();
    updateSsvepStatus();
    initializeVideoViewport();
    switchPage(choiceDisplayMode ? "choices" : "games", {
        fullscreen: choiceDisplayMode
    });

    window.LiveTalkingSSVEP = {
        enable: function() {
            setSsvepEnabled(true);
        },
        disable: function() {
            setSsvepEnabled(false);
        },
        setOriginalColor: setSsvepOriginalColor,
        selectTarget: selectChoiceBySsvepTarget
    };

    $("#avatar-grid").on("click", ".avatar-card", function() {
        var avatar = getAvatarById($(this).data("avatarId"));
        if (isCameraAvatar(avatar)) {
            if (gameState.id === "age") {
                openCameraCapture();
            } else {
                switchPage("selection");
                $("#camera-upload-input").trigger("click");
            }
        } else {
            cancelUnclaimedCapture();
            closeCameraCapture();
            setCurrentAvatar(avatar.id);
            enterConversation();
        }
    });

    var gameNames = {
        age: "穿越时空和自己对话",
        dynasty: "穿越时空和历史人物对话"
    };
    $("#game-grid").on("click", ".game-card", function() {
        var gameId = String($(this).data("gameId") || "");
        $("#game-grid .game-card").removeClass("selected");
        $(this).addClass("selected");
        gameState.id = gameId;
        $("#chat-message").val(gameId === "dynasty"
            ? "我想玩「史境寻声」：请你以历史人物的口吻，考我一些关于历代朝代的问题。"
            : "");
        $("#game-next-label").text(gameId === "age" ? "开始自拍" : "选择历史人物");
        $("#game-next-btn").prop("disabled", false);
        renderAvatarCards();
        $("#enter-chat-btn").prop("disabled", !currentAvatar);
        if (gameId === "age") {
            $("#game-next-btn").trigger("click");
        }
    });

    $("#game-next-btn").on("click", function() {
        if (!gameState.id) {
            return;
        }
        $("#selected-game-note").text("当前玩法：" + gameNames[gameState.id]);
        renderAvatarCards();
        $("#avatar-selection-page").toggleClass("photo-only-mode", gameState.id === "age");
        switchPage("selection");
    });

    $("#game-skip-btn").on("click", function() {
        gameState.id = "";
        $("#selected-game-note").text("当前玩法：未选择");
        $("#avatar-selection-page").removeClass("photo-only-mode");
        renderAvatarCards();
        switchPage("selection");
    });

    $("#selection-back-btn").on("click", function() {
        $("#avatar-selection-page").removeClass("photo-only-mode");
        switchPage("games");
    });

    $("#console-enter-chat-btn").on("click", function() {
        if (!currentAvatar) {
            return;
        }
        enterConversation();
    });

    $("#stage-selection-btn").on("click", function() {
        stop();
        switchPage("selection");
    });

    $("#nav-btn-games").on("click", function() { switchPage("games"); });
    $("#nav-btn-console").on("click", function() { switchPage("console"); });

    $("#camera-take-photo").on("click", captureCameraPhoto);
    $("#camera-upload-image").on("click", function() {
        $("#camera-upload-input").trigger("click");
    });
    $("#camera-upload-input").on("change", selectUploadedAvatarImage);
    $("#camera-retake").on("click", function() {
        resetCameraPhoto();
        setCameraStatus("请调整位置后重新拍照。", false);
    });
    $("#camera-confirm").on("click", uploadCameraCapture);
    $("#camera-cancel").on("click", function() {
        if (gameState.id === "age") {
            switchPage("games");
            return;
        }
        cancelUnclaimedCapture();
        closeCameraCapture();
        $("#enter-chat-btn").prop("disabled", !currentAvatar);
    });

    $("#enter-chat-btn").on("click", function() {
        if (!currentAvatar) {
            return;
        }
        enterConversation();
    });

    $("#conversation-connect-btn").on("click", function() {
        start({ fullscreen: false });
    });
    $("#conversation-start-btn").on("click", startConversation);
    $("#conversation-choices-btn").on("click", openChoiceDisplay);

    $("#back-to-selection-btn").on("click", function() {
        stop();
        switchPage("selection");
    });

    // ---- 三页导航：控制台 / 对话全屏 / 选项分屏 ----
    $("#nav-btn-console").on("click", function() { switchPage("console"); });
    $("#nav-btn-stage").on("click", function() { switchPage("conversation"); });
    $("#nav-btn-choices").on("click", openChoiceDisplay);
    $("#console-choices-btn").on("click", openChoiceDisplay);
    $("#console-stage-btn").on("click", function() { switchPage("conversation"); });
    $("#stage-back-btn").on("click", function() { switchPage("console"); });
    $("#stage-choices-btn").on("click", openChoiceDisplay);
    $("#choices-stage-btn").on("click", function() {
        if (choiceDisplayMode) {
            if (window.opener && !window.opener.closed) {
                window.opener.postMessage({ type: "livetalking-display-nav", page: "conversation" }, "*");
            }
            window.close();
            return;
        }
        switchPage("conversation");
    });
    $("#choices-console-btn").on("click", function() {
        if (choiceDisplayMode) {
            if (window.opener && !window.opener.closed) {
                window.opener.postMessage({ type: "livetalking-display-nav", page: "console" }, "*");
            }
            window.close();
            return;
        }
        switchPage("console");
    });
    $("#choice-display-btn").on("click", openChoiceDisplay);
    $("#ssvep-toggle-mirror").on("change", function() {
        setSsvepEnabled($(this).prop("checked"));
    });
    $("#ssvep-flash-btn").on("click", function() {
        setSsvepEnabled(!ssvepState.enabled);
    });

    $("#video-size-slider").on("input", function() {
        var value = $(this).val();
        $("#video-size-value").text(value + "%");
        $("#video").css("--video-scale", Number(value) / 100);
    });

    $("#start").on("click", function() {
        start();
    });

    $("#stop").on("click", function() {
        stop();
    });

    $("#choice-init-btn").on("click", function() {
        requestChoiceInit().then(function (ok) {
            if (ok) {
                switchPage("choices");
            }
        });
    });

    $("#choice-reset-btn").on("click", function() {
        requestChoiceReset();
    });

    function syncLlmProviderFromSelect(selectEl) {
        var group = $(selectEl).find("option:selected").parent("optgroup");
        if (group.length) {
            llmState.provider = String(group.attr("data-provider") || llmState.provider);
        }
    }

    function pushLlmSettings() {
        if (!ensureSessionReady()) {
            return Promise.resolve();
        }
        return postJson("/api/llm/settings", {
            sessionid: String(document.getElementById("sessionid").value),
            enabled: llmState.enabled,
            provider: llmState.provider,
            model: llmState.model
        }).then(function(payload) {
            if (payload && payload.data) {
                llmState.enabled = !!payload.data.enabled;
                llmState.provider = payload.data.provider || llmState.provider;
                llmState.model = payload.data.model || llmState.model;
            }
            saveLlmState();
            updateLlmSettingsUi();
        }).catch(function(error) {
            console.error(error);
            $("#llm-live-note").text("切换失败：" + error.message);
        });
    }

    $("#llm-enabled").on("change", function() {
        llmState.enabled = $(this).prop("checked");
        saveLlmState();
        updateLlmSettingsUi();
    });
    $("#llm-model").on("change", function() {
        llmState.model = $(this).val();
        syncLlmProviderFromSelect(this);
        saveLlmState();
        updateLlmSettingsUi();
    });
    $("#llm-enabled-live").on("change", function() {
        llmState.enabled = $(this).prop("checked");
        saveLlmState();
        updateLlmSettingsUi();
        pushLlmSettings();
    });
    $("#llm-model-live").on("change", function() {
        llmState.model = $(this).val();
        syncLlmProviderFromSelect(this);
        saveLlmState();
        updateLlmSettingsUi();
        pushLlmSettings();
    });
    $("#llm-refresh").on("click", function() {
        loadLlmOptions();
    });
    $("#llm-refresh-live").on("click", function() {
        loadLlmOptions();
    });
    updateLlmSettingsUi();
    loadLlmOptions();

    $("#choice-display-btn").on("click", function() {
        openChoiceDisplay();
    });

    $("#ssvep-toggle").on("change", function() {
        setSsvepEnabled(this.checked);
    });

    $("#ssvep-original-color-toggle").on("change", function() {
        setSsvepOriginalColor(this.checked);
    });

    $("#choice-options").on("click", ".choice-btn", function() {
        requestChoiceSelect($(this).data("choiceId"));
    });

    $("#btn_start_record").on("click", function() {
        fetch("/record", {
            body: JSON.stringify({
                type: "start_record",
                sessionid: String(document.getElementById("sessionid").value)
            }),
            headers: {
                "Content-Type": "application/json"
            },
            method: "POST"
        }).then(function(response) {
            if (response.ok) {
                $("#btn_start_record").prop("disabled", true);
                $("#btn_stop_record").prop("disabled", false);
                $("#recording-indicator").addClass("active");
            }
        }).catch(function(error) {
            console.error("Error:", error);
        });
    });

    $("#btn_stop_record").on("click", function() {
        fetch("/record", {
            body: JSON.stringify({
                type: "end_record",
                sessionid: String(document.getElementById("sessionid").value)
            }),
            headers: {
                "Content-Type": "application/json"
            },
            method: "POST"
        }).then(function(response) {
            if (response.ok) {
                $("#btn_start_record").prop("disabled", false);
                $("#btn_stop_record").prop("disabled", true);
                $("#recording-indicator").removeClass("active");
            }
        }).catch(function(error) {
            console.error("Error:", error);
        });
    });

    $("#echo-form").on("submit", function(e) {
        e.preventDefault();
        var message = $("#message").val();
        if (!message.trim()) {
            return;
        }

        postJson("/human", {
                text: message,
                type: "echo",
                interrupt: true,
                sessionid: String(document.getElementById("sessionid").value)
        }).then(function() {
            addChatMessage('Broadcast text sent: "' + message + '"', "system");
        }).catch(function(error) {
            console.error(error);
            addChatMessage("Broadcast request failed: " + error.message, "system");
        });

        $("#message").val("");
    });

    $("#chat-form").on("submit", function(e) {
        e.preventDefault();
        var message = $("#chat-message").val();
        if (!message.trim()) {
            return;
        }

        postJson("/human", {
                text: message,
                type: "chat",
                interrupt: true,
                sessionid: String(document.getElementById("sessionid").value)
        }).catch(function(error) {
            console.error(error);
            var failure = error.message === "llm_disabled"
                ? "还没接入大模型：请先打开「接入大模型」开关。"
                : "Chat request failed: " + error.message;
            addChatMessage(failure, "system");
        });

        addChatMessage(message, "user");
        $("#chat-message").val("");
    });

    var mediaRecorder = null;
    var isRecording = false;
    var recognition = null;
    var SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

    if (SpeechRecognition) {
        recognition = new SpeechRecognition();
        recognition.continuous = true;
        recognition.interimResults = true;
        recognition.lang = "zh-CN";

        recognition.onresult = function(event) {
            var interimTranscript = "";
            var finalTranscript = "";

            for (var i = event.resultIndex; i < event.results.length; i += 1) {
                if (event.results[i].isFinal) {
                    finalTranscript += event.results[i][0].transcript;
                } else {
                    interimTranscript += event.results[i][0].transcript;
                    $("#chat-message").val(interimTranscript);
                }
            }

            if (finalTranscript) {
                $("#chat-message").val(finalTranscript);
            }
        };
    }

    $("#voice-record-btn").on("mousedown touchstart", function(e) {
        e.preventDefault();
        startVoiceRecording();
    }).on("mouseup mouseleave touchend", function() {
        if (isRecording) {
            stopVoiceRecording();
        }
    });

    function startVoiceRecording() {
        if (isRecording) {
            return;
        }

        navigator.mediaDevices.getUserMedia({ audio: true }).then(function(stream) {
            mediaRecorder = new MediaRecorder(stream);
            mediaRecorder.start();
            isRecording = true;
            $("#voice-record-btn").addClass("recording-pulse").css("background-color", "#dc2626");

            if (recognition) {
                recognition.start();
            }
        }).catch(function(error) {
            console.error("Microphone access failed:", error);
            alert("Microphone permission is unavailable. Please check browser settings.");
        });
    }

    function stopVoiceRecording() {
        if (!isRecording || !mediaRecorder) {
            return;
        }

        mediaRecorder.stop();
        isRecording = false;
        mediaRecorder.stream.getTracks().forEach(function(track) {
            track.stop();
        });

        $("#voice-record-btn").removeClass("recording-pulse").css("background-color", "");

        if (recognition) {
            recognition.stop();
        }

        setTimeout(function() {
            var recognizedText = $("#chat-message").val().trim();
            if (!recognizedText) {
                return;
            }

            postJson("/human", {
                    text: recognizedText,
                    type: "chat",
                    interrupt: true,
                    sessionid: String(document.getElementById("sessionid").value)
            }).catch(function(error) {
                console.error(error);
                addChatMessage("Voice send failed: " + error.message, "system");
            });

            addChatMessage(recognizedText, "user");
            $("#chat-message").val("");
        }, 500);
    }

});
