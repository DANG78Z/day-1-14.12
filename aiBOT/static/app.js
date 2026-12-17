const form = document.querySelector("#chat-form");
const promptInput = document.querySelector("#prompt");
const messagesEl = document.querySelector("#messages");
const welcomeEl = document.querySelector("#welcome");
const sendButton = document.querySelector("#send-button");
const sidebar = document.querySelector("#sidebar");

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

function appendMessage(role, content, analysis = null) {
  const wrapper = document.createElement("article");
  wrapper.className = `message ${role}`;
  const bubble = document.createElement("div");
  bubble.className = "bubble";
  bubble.innerHTML = renderMarkdown(content);
  if (analysis?.category) {
    const badge = document.createElement("span");
    badge.className = "analysis";
    badge.textContent = `${analysis.category} · ${analysis.confidence}%`;
    bubble.appendChild(badge);
  }
  if (role === "assistant") {
    const avatar = document.createElement("div");
    avatar.className = "avatar";
    const mark = document.createElement("img");
    mark.src = "/dang-mark.svg";
    mark.alt = "DANGASSIST";
    avatar.appendChild(mark);
    avatar.setAttribute("aria-label", "DANGASSIST");
    wrapper.append(avatar, bubble);
  } else {
    wrapper.append(bubble);
  }
  messagesEl.appendChild(wrapper);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });
}

function appendTyping() {
  const wrapper = document.createElement("article");
  wrapper.className = "message assistant";
  wrapper.id = "typing";
  wrapper.innerHTML = '<div class="avatar" aria-label="DANGASSIST"><img src="/dang-mark.svg" alt="DANGASSIST"></div><div class="bubble"><div class="typing"><i></i><i></i><i></i></div></div>';
  messagesEl.appendChild(wrapper);
}

async function sendPrompt(content) {
  if (!content.trim()) return;
  welcomeEl.hidden = true;
  appendMessage("user", content);
  messages.push({ role: "user", content });
  promptInput.value = "";
  promptInput.style.height = "auto";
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
    appendMessage("assistant", data.reply, data.analysis);
    messages.push({ role: "assistant", content: data.reply, analysis: data.analysis });
  } catch (error) {
    document.querySelector("#typing")?.remove();
    appendMessage("assistant", `Ошибка: ${error.message}`);
  } finally {
    sendButton.disabled = false;
    promptInput.focus();
  }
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

fetch("/api/health")
  .then(response => response.json())
  .then(data => {
    const dot = document.querySelector(".status-dot");
    const status = document.querySelector("#api-status");
    dot.classList.add(data.ai_configured ? "ok" : "error");
    status.textContent = data.ai_configured ? "Подключено" : "Ключ не настроен";
  })
  .catch(() => {
    document.querySelector(".status-dot").classList.add("error");
    document.querySelector("#api-status").textContent = "Сервер недоступен";
  });


