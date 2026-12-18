const form = document.querySelector("#chat-form");
const promptInput = document.querySelector("#prompt");
const messagesEl = document.querySelector("#messages");
const welcomeEl = document.querySelector("#welcome");
const chatSignature = document.querySelector("#chat-signature");
const sendButton = document.querySelector("#send-button");
const sidebar = document.querySelector("#sidebar");
const heroStage = document.querySelector(".hero-stage");
const chatView = document.querySelector("#chat-view");
const companionStage = document.querySelector("#companion-stage");
const chatCompanion = document.querySelector("#chat-companion");
const companionStatus = document.querySelector("#companion-status-text");

let messages = [];

function escapeHtml(value) {
  return value.replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"
  }[char]));
}

function renderMarkdown(text) {
  const escaped = escapeHtml(text);
  const codeBlocks = [];
  const withBlocks = escaped.replace(/```([\w+-]*)\n([\s\S]*?)```/g, (_, lang, code) => {
    const index = codeBlocks.push({ lang, code }) - 1;
    return `\u0000CODE${index}\u0000`;
  });
  let html = withBlocks
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\n/g, "<br>");
  html = html.replace(/\u0000CODE(\d+)\u0000/g, (_, index) => {
    const block = codeBlocks[Number(index)];
    return `<pre><code>${block.code}</code></pre>`;
  });
  return html;
}

function createMascotAvatar() {
  const avatar = document.createElement("div");
  avatar.className = "avatar dengo-avatar";
  avatar.setAttribute("aria-label", "Дэнго, звёздный проводник DANG");

  const face = document.createElement("span");
  face.className = "dengo-avatar-face";
  for (const eyeClass of ["dengo-avatar-eye-left", "dengo-avatar-eye-right"]) {
    const eye = document.createElement("i");
    eye.className = eyeClass;
    face.appendChild(eye);
  }
  const mouth = document.createElement("i");
  mouth.className = "dengo-avatar-mouth";
  face.appendChild(mouth);
  avatar.appendChild(face);
  return avatar;
}

function appendAnalysisBadge(bubble, analysis) {
  if (!analysis?.category) return;
  const badge = document.createElement("span");
  badge.className = "analysis";
  badge.textContent = `${analysis.category} · ${analysis.confidence}%`;
  bubble.appendChild(badge);
}

function appendGeneratedImages(bubble, images) {
  for (const imagePath of images) {
    if (typeof imagePath !== "string" ||
        !/^\/api\/images\/[0-9a-f-]{36}$/i.test(imagePath)) continue;
    const image = document.createElement("img");
    image.className = "generated-image";
    image.src = imagePath;
    image.alt = "Сгенерированное изображение";
    image.loading = "lazy";
    bubble.appendChild(image);
  }
}

function appendMessage(role, content, analysis = null, images = [], animateText = false) {
  const wrapper = document.createElement("article");
  wrapper.className = `message ${role}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  if (animateText) bubble.classList.add("is-typing");
  else bubble.innerHTML = renderMarkdown(content);

  let avatar = null;
  if (role === "assistant") {
    avatar = createMascotAvatar();
    wrapper.append(avatar, bubble);
  } else {
    wrapper.append(bubble);
  }
  if (!animateText) {
    appendAnalysisBadge(bubble, analysis);
    appendGeneratedImages(bubble, images);
  }
  messagesEl.appendChild(wrapper);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
  return { avatar, bubble };
}

function wait(milliseconds) {
  return new Promise(resolve => window.setTimeout(resolve, milliseconds));
}

function activateConversation() {
  const heroMascot = heroStage?.querySelector(".guide-character");
  if (!companionStage.firstElementChild && heroMascot) {
    const mascot = heroMascot.cloneNode(true);
    mascot.classList.remove("is-speaking");
    mascot.style.removeProperty("--look-x");
    mascot.style.removeProperty("--look-y");
    mascot.style.removeProperty("--scene-x");
    mascot.style.removeProperty("--scene-y");
    mascot.style.removeProperty("--scene-tilt-x");
    mascot.style.removeProperty("--scene-tilt-y");
    companionStage.appendChild(mascot);
  }
  chatView.classList.add("is-chatting");
}

function setCompanionState(state) {
  const isThinking = state === "thinking";
  const isSpeaking = state === "speaking";
  const mascot = companionStage.querySelector(".guide-character");
  chatCompanion.classList.toggle("is-thinking", isThinking);
  chatCompanion.classList.toggle("is-speaking", isSpeaking);
  mascot?.classList.toggle("is-thinking", isThinking);
  mascot?.classList.toggle("is-speaking", isSpeaking);
  companionStatus.textContent = isThinking
    ? "Ищу удачный ответ"
    : isSpeaking
      ? "Делюсь находкой"
      : "Слушаю тебя";
}

function appendFallingGlyph(container, character, index, className) {
  if (character === "\n") {
    container.appendChild(document.createElement("br"));
    return;
  }
  if (character === " ") {
    container.appendChild(document.createTextNode(" "));
    return;
  }
  const glyph = document.createElement("span");
  glyph.className = className;
  glyph.textContent = character;
  glyph.style.setProperty("--glyph-delay", `${(index % 18) * 9}ms`);
  container.appendChild(glyph);
}

async function revealAssistantText(message, content, analysis, images) {
  const characters = Array.from(content);
  const chunkSize = Math.max(1, Math.ceil(characters.length / 260));
  const interval = characters.length > 700 ? 8 : 13;
  const caret = document.createElement("span");
  caret.className = "typing-caret";
  caret.setAttribute("aria-hidden", "true");
  message.bubble.appendChild(caret);
  message.avatar.classList.add("is-speaking");
  setCompanionState("speaking");

  if (!window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    for (let index = 0; index < characters.length; index += chunkSize) {
      const batch = document.createDocumentFragment();
      const chunk = characters.slice(index, index + chunkSize);
      if (characters.length > 1200) {
        appendFallingGlyph(batch, chunk.join(""), index, "reply-glyph");
      } else {
        chunk.forEach((character, offset) => {
          appendFallingGlyph(batch, character, index + offset, "reply-glyph");
        });
      }
      message.bubble.insertBefore(batch, caret);
      messagesEl.scrollTop = messagesEl.scrollHeight;
      await wait(interval);
    }
    await wait(300);
  }

  message.bubble.classList.remove("is-typing");
  message.bubble.innerHTML = renderMarkdown(content);
  appendAnalysisBadge(message.bubble, analysis);
  appendGeneratedImages(message.bubble, images);
  message.avatar.classList.remove("is-speaking");
  setCompanionState("idle");
}

function appendTyping() {
  const wrapper = document.createElement("article");
  wrapper.className = "message assistant";
  wrapper.id = "typing";
  const avatar = createMascotAvatar();
  avatar.classList.add("is-thinking");
  setCompanionState("thinking");
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.innerHTML = '<div class="typing"><i></i><i></i><i></i></div>';
  wrapper.append(avatar, bubble);
  messagesEl.appendChild(wrapper);
}

async function requestAssistantResponse() {
  sendButton.disabled = true;
  appendTyping();

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ messages })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || "Ошибка сервера");
    document.querySelector("#typing")?.remove();
    const message = appendMessage("assistant", data.reply, data.analysis, data.images, true);
    await revealAssistantText(message, data.reply, data.analysis, data.images);
    messages.push({ role: "assistant", content: data.reply, analysis: data.analysis });
  } catch (error) {
    document.querySelector("#typing")?.remove();
    const errorMessage = `Ошибка: ${error.message}`;
    const message = appendMessage("assistant", errorMessage, null, [], true);
    await revealAssistantText(message, errorMessage, null, []);
    const retryButton = document.createElement("button");
    retryButton.className = "retry-request";
    retryButton.type = "button";
    retryButton.textContent = "Повторить запрос";
    retryButton.addEventListener("click", async () => {
      if (sendButton.disabled) return;
      message.bubble.closest(".message")?.remove();
      await requestAssistantResponse();
    });
    message.bubble.appendChild(retryButton);
  } finally {
    setCompanionState("idle");
    sendButton.disabled = false;
    promptInput.focus();
  }
}

async function sendPrompt(content) {
  if (!content.trim() || sendButton.disabled) return;
  activateConversation();
  welcomeEl.hidden = true;
  chatSignature.hidden = true;
  appendMessage("user", content);
  messages.push({ role: "user", content });
  promptInput.value = "";
  promptInput.style.height = "auto";
  await requestAssistantResponse();
}

form.addEventListener("submit", event => {
  event.preventDefault();
  sendPrompt(promptInput.value);
});

promptInput.addEventListener("keydown", event => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    form.requestSubmit();
  }
});

promptInput.addEventListener("input", () => {
  promptInput.style.height = "auto";
  promptInput.style.height = `${Math.min(promptInput.scrollHeight, 180)}px`;
});

document.querySelectorAll("[data-prompt]").forEach(button => {
  button.addEventListener("click", () => sendPrompt(button.dataset.prompt));
});

document.querySelector("#mobile-menu").addEventListener("click", () => sidebar.classList.toggle("open"));

document.querySelector("#theme-button").addEventListener("click", () => {
  document.documentElement.classList.toggle("light");
});

async function animateHeroGreeting() {
  const greeting = document.querySelector("#guide-greeting");
  if (!greeting || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const characters = Array.from(greeting.textContent);
  greeting.textContent = "";
  const mascot = heroStage?.querySelector(".guide-character");
  mascot?.classList.add("is-speaking");
  for (const [index, character] of characters.entries()) {
    appendFallingGlyph(greeting, character, index, "greeting-glyph");
    await wait(24);
  }
  await wait(180);
  mascot?.classList.remove("is-speaking");
}

animateHeroGreeting();

heroStage?.addEventListener("pointermove", event => {
  const bounds = heroStage.getBoundingClientRect();
  const x = (event.clientX - bounds.left) / bounds.width - 0.5;
  const y = (event.clientY - bounds.top) / bounds.height - 0.5;
  heroStage.style.setProperty("--scene-x", `${-x * 12}px`);
  heroStage.style.setProperty("--scene-y", `${-y * 12}px`);
  heroStage.style.setProperty("--scene-tilt-x", `${x * 7}deg`);
  heroStage.style.setProperty("--scene-tilt-y", `${-y * 7}deg`);
  const mascot = heroStage.querySelector(".guide-character");
  mascot?.style.setProperty("--look-x", `${x * 4}px`);
  mascot?.style.setProperty("--look-y", `${y * 3}px`);
});

heroStage?.addEventListener("pointerleave", () => {
  heroStage.style.setProperty("--scene-x", "0px");
  heroStage.style.setProperty("--scene-y", "0px");
  heroStage.style.setProperty("--scene-tilt-x", "0deg");
  heroStage.style.setProperty("--scene-tilt-y", "0deg");
  const mascot = heroStage.querySelector(".guide-character");
  mascot?.style.setProperty("--look-x", "0px");
  mascot?.style.setProperty("--look-y", "0px");
});

fetch("/api/health")
  .then(response => response.json())
  .then(data => {
    const dot = document.querySelector(".status-dot");
    const status = document.querySelector("#api-status");
    dot.classList.add(data.ai_configured ? "ok" : "error");
    status.textContent = data.ai_configured ? "Ключ настроен" : "Ключ не настроен";
  })
  .catch(() => {
    document.querySelector(".status-dot").classList.add("error");
    document.querySelector("#api-status").textContent = "Сервер недоступен";
  });


