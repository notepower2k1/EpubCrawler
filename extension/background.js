chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  if (msg.action === "wteOpenPanel" && sender.frameId === 0
      && Number.isInteger(sender.tab?.id) && ["ai", "crawl", "config"].includes(msg.section)) {
    const {id, windowId} = sender.tab;
    const key = "wtePanelRoute:" + windowId;
    chrome.sidePanel.open({tabId: id}).then(async () => {
      await chrome.storage.session.set({[key]: {section: msg.section, tabId: id}});
      sendResponse({ok: true});
    }).catch(() => sendResponse({ok: false}));
    return true;
  }
  if (sender.url === chrome.runtime.getURL("popup.html")
      && ["wteAiSubmit", "wteAiRead", "wteAiLog", "wteAiCheck", "wteAiOpen"].includes(msg.action)) {
    const operation = {
      wteAiSubmit: submitAiPrompt, wteAiRead: readAiReply,
      wteAiCheck: checkAiService,
      wteAiOpen: request => checkAiService({...request, open: true}),
      wteAiLog: request => logAiStep(request.requestId, request.stage, request.metadata),
    }[msg.action];
    operation(msg).then(sendResponse, async () => {
      if (msg.action !== "wteAiLog") {
        await logAiStep(msg.requestId, "ai.execution.error", {action: msg.action, provider: msg.provider});
      }
      sendResponse({ok: false});
    });
    return true;
  }
  if (msg.action === "elementPicked") {
    chrome.runtime.sendMessage({
      action: "elementPicked",
      selector: msg.selector,
      type: msg.type,
      url: msg.url
    });
  }
});

let aiLogWrites = Promise.resolve();
function logAiStep(requestId, stage, metadata = {}) {
  const event = {time: new Date().toISOString(), request: requestId?.slice(0, 8), stage, ...metadata};
  console.info("[EpubCrawler AI]", event);
  aiLogWrites = aiLogWrites.catch(() => {}).then(async () => {
    const {wteAiLogs = []} = await chrome.storage.session.get("wteAiLogs");
    await chrome.storage.session.set({wteAiLogs: [...wteAiLogs.slice(-59), event]});
  });
  return aiLogWrites.catch(() => {});
}

const aiProviders = {
  chatgpt: {
    url: "https://chatgpt.com/?temporary-chat=true",
    composers: "#prompt-textarea, textarea[data-id='root']",
    send: "#composer-submit-button, button[data-testid='send-button'], button[data-testid='composer-send-button']",
    replies: "[data-message-author-role='assistant'], [data-turn='assistant'], [data-markdown-text-style='assistant-message'], [data-dil-response], .agent-turn",
    replyBody: "[data-dil-response], .markdown, .prose",
    prompts: "[data-message-author-role='user'], [data-turn='user'], [data-markdown-text-style='user-message']",
    stop: "button[data-testid='stop-button'], button[data-testid='composer-stop-button']",
  },
  gemini: {
    url: "https://gemini.google.com/app",
    composers: "rich-textarea [contenteditable='true'], .ql-editor[contenteditable='true']",
    send: "button.send-button, button[data-test-id='send-button'], button[aria-label='Send message'], button[aria-label='Gửi tin nhắn']",
    replies: "model-response, [data-test-id='model-response'], .model-response-text, .response-container, message-content",
    replyBody: "message-content",
    prompts: "user-query",
    stop: "button.stop-button, button[aria-label*='Stop' i], button[aria-label*='Dừng' i]",
  },
};

// Runs in the provider tab. Return UI state only, never account details or cookies.
function inspectAiService(origin, composerSelectors) {
  if (location.origin !== origin) return {state: "unknown"};
  const visible = node => node.getClientRects().length
    && getComputedStyle(node).visibility !== "hidden"
    && !node.closest("[hidden], [aria-hidden='true']");
  const login = [...document.querySelectorAll("a, button, [role='button']")].some(node =>
    visible(node) && (/^(log in|sign in|đăng nhập)$/i.test((node.innerText || "").trim())
      || /\/auth\/login|accounts\.google\.com\/ServiceLogin/i.test(node.getAttribute("href") || "")));
  if (login) return {state: "login_required"};
  const accountSelectors = [
    "[data-testid='profile-button']", "[data-testid='accounts-profile-button']",
    "[data-testid='user-menu-button']", "a[href*='accounts.google.com/SignOutOptions']",
    "button[aria-label*='Google Account']", "a[aria-label*='Google Account']",
    "button[aria-label*='Tài khoản Google']", "a[aria-label*='Tài khoản Google']",
    "button[aria-label*='Open profile menu']", "button[aria-label*='Account menu']"
  ].join(",");
  const account = [...document.querySelectorAll(accountSelectors)].some(visible);
  const composer = [...document.querySelectorAll(composerSelectors)].some(node =>
    visible(node) && (node instanceof HTMLTextAreaElement && !node.disabled && !node.readOnly
      || node.isContentEditable && node.getAttribute("aria-disabled") !== "true"));
  return {state: account && composer ? "ready" : "unknown"};
}

async function inspectAiServiceTab(tabId, provider) {
  const {url, composers} = aiProviders[provider];
  const tab = await chrome.tabs.get(tabId);
  const current = new URL(tab.url || url);
  if (current.hostname === "accounts.google.com" || current.hostname === "auth.openai.com"
      || /\/auth\/login/.test(current.pathname)) return {state: "login_required"};
  if (tab.status !== "complete" || current.origin !== new URL(url).origin) return {state: "unknown"};
  const [{result}] = await chrome.scripting.executeScript({
    target: {tabId}, func: inspectAiService, args: [new URL(url).origin, composers],
  });
  return result || {state: "unknown"};
}

async function checkAiService({provider, sourceTabId, open = false}) {
  if (!Object.hasOwn(aiProviders, provider) || !Number.isInteger(sourceTabId)) return {ok: false};
  const source = await chrome.tabs.get(sourceTabId);
  const key = "wteAiService:" + provider + ":" + source.windowId;
  const saved = (await chrome.storage.session.get(key))[key];
  let tab;
  if (Number.isInteger(saved)) {
    try {
      const candidate = await chrome.tabs.get(saved);
      const host = new URL(candidate.url || "").hostname;
      const allowed = provider === "chatgpt" ? ["chatgpt.com", "auth.openai.com"]
        : ["gemini.google.com", "accounts.google.com"];
      if (candidate.windowId === source.windowId && allowed.includes(host)) tab = candidate;
    } catch { /* The user may have closed the service tab. */ }
  }
  if (!tab) {
    tab = await chrome.tabs.create({url: aiProviders[provider].url, windowId: source.windowId, active: open});
    await chrome.storage.session.set({[key]: tab.id});
  } else if (open) {
    await chrome.tabs.update(tab.id, {active: true});
  }
  if (open) return {ok: true, state: "unknown", tabId: tab.id};
  const deadline = Date.now() + 12000;
  while (Date.now() < deadline) {
    try {
      const result = await inspectAiServiceTab(tab.id, provider);
      if (result.state !== "unknown") {
        if (result.state === "ready") {
          try {
            await chrome.tabs.remove(tab.id);
            await chrome.storage.session.remove(key);
          } catch { /* A concurrently closed tab is already cleaned up. */ }
        }
        return {ok: true, ...result, tabId: tab.id};
      }
    } catch {
      return {ok: true, state: "unknown", tabId: tab.id};
    }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  return {ok: true, state: "unknown", tabId: tab.id};
}

function fillAiComposer(origin, selectors, prompt) {
  if (location.origin !== origin) return "wrong-page";
  const composer = [...document.querySelectorAll(selectors)].find(node =>
    (node instanceof HTMLTextAreaElement && !node.disabled && !node.readOnly || node.isContentEditable)
      && node.getClientRects().length);
  if (!composer) return "waiting";
  const read = () => composer instanceof HTMLTextAreaElement ? composer.value : composer.innerText;
  if (read().trim()) return "draft-present";
  composer.focus();
  if (composer instanceof HTMLTextAreaElement) {
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(composer, prompt);
    composer.dispatchEvent(new InputEvent("input", {bubbles: true, inputType: "insertText", data: prompt}));
  } else {
    const range = document.createRange();
    range.selectNodeContents(composer);
    const selection = document.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    document.execCommand("insertText", false, prompt);
  }
  const normalize = value => value.replace(/\s+/g, " ").trim();
  return normalize(read()) === normalize(prompt) ? "filled" : "failed";
}

function checkTemporaryChat(origin, provider, allowClick) {
  if (location.origin !== origin) return "waiting";
  if (provider === "chatgpt") {
    return new URL(location.href).searchParams.get("temporary-chat") === "true" ? "active" : "waiting";
  }
  const buttons = [...document.querySelectorAll("button, [role='button']")].filter(node =>
    node.matches(".temp-chat-button") || /temporary chat|cuộc trò chuyện tạm thời/i.test(node.getAttribute("aria-label") || ""));
  if (document.querySelector("chat-window.is-temporary-chat, .temp-chat-button.temp-chat-on")
      || buttons.some(node => node.getAttribute("aria-pressed") === "true"
        || node.getAttribute("aria-checked") === "true")) return "active";
  const toggle = allowClick && buttons.find(node => node.getClientRects().length
    && !node.disabled && node.getAttribute("aria-disabled") !== "true");
  if (!toggle) return "waiting";
  toggle.click();
  return "clicked";
}

function clickAiSend(origin, selectors, composerSelectors, prompt, provider) {
  if (location.origin !== origin) return false;
  const temporary = provider === "chatgpt"
    ? new URL(location.href).searchParams.get("temporary-chat") === "true"
    : Boolean(document.querySelector("chat-window.is-temporary-chat, .temp-chat-button.temp-chat-on"))
      || [...document.querySelectorAll("[aria-pressed='true'], [aria-checked='true']")].some(node =>
        node.matches(".temp-chat-button") || /temporary chat|cuộc trò chuyện tạm thời/i.test(node.getAttribute("aria-label") || ""));
  if (!temporary) return false;
  const normalize = value => value.replace(/\s+/g, " ").trim();
  const expected = normalize(prompt);
  const matchingDraft = [...document.querySelectorAll(composerSelectors)].some(node =>
    node.getClientRects().length && normalize(node.value ?? node.innerText ?? "") === expected);
  if (!matchingDraft) return false;
  const button = [...document.querySelectorAll(selectors)].find(node =>
    node.getClientRects().length && !node.disabled && node.getAttribute("aria-disabled") !== "true");
  if (!button) return false;
  button.click();
  return true;
}

function inspectAiReply(origin, selectors, stopSelectors, promptSelectors, requestId, bodySelectors, provider) {
  if (location.origin !== origin) return null;
  const visible = node => node.getClientRects().length
    && getComputedStyle(node).visibility === "visible"
    && !node.closest("[hidden], [aria-hidden='true']");
  const outermost = nodes => nodes.filter(node => !nodes.some(other => other !== node && other.contains(node)));
  const replies = outermost([...document.querySelectorAll(selectors)].filter(visible));
  const prompts = outermost([...document.querySelectorAll(promptSelectors)].filter(visible));
  const isAfter = (node, preceding) =>
    Boolean(preceding.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING);
  const promptIndex = prompts.findLastIndex(node => node.textContent.includes(requestId));
  const prompt = prompts[promptIndex];
  const nextPrompt = prompts[promptIndex + 1];
  const scopedReplies = prompt
    ? replies.filter(node => isAfter(node, prompt) && (!nextPrompt || isAfter(nextPrompt, node)))
    : replies;
  const lastReply = scopedReplies.at(-1);
  const bodies = lastReply ? outermost([
    ...(lastReply.matches(bodySelectors) ? [lastReply] : []),
    ...lastReply.querySelectorAll(bodySelectors),
  ].filter(visible)) : [];
  // Gemini mounts its response shell before message-content, with status and
  // reasoning text in sibling nodes. Only the answer body is a model reply.
  const answer = bodies.length ? bodies : provider === "gemini" || !lastReply ? [] : [lastReply];
  const blocks = answer.flatMap(node => [
    ...node.querySelectorAll("pre, code, [data-d-component='code'], [data-d-component='code-block']"),
  ]).filter(visible).flatMap(node => {
    const clone = node.cloneNode(true);
    clone.querySelectorAll("button, [data-line-number], [aria-hidden='true']").forEach(child => child.remove());
    return [clone.textContent.trim(), node.textContent.trim()].map(text => text.slice(0, 12000));
  });
  const text = answer.map(node => node.innerText?.trim()).filter(Boolean).join("\n");
  const busy = [...document.querySelectorAll(stopSelectors)].some(visible);
  return {
    text: text.slice(0, 12000), blocks: [...new Set(blocks)].slice(0, 12),
    busy, matchedPrompt: Boolean(prompt), replyShellFound: Boolean(lastReply), answerBodies: answer.length,
  };
}

async function submitAiPrompt({provider, prompt, sourceTabId, requestId}) {
  if (!Object.hasOwn(aiProviders, provider) || typeof prompt !== "string"
      || !prompt.trim() || prompt.length > 30000 || !Number.isInteger(sourceTabId)
      || !/^[a-f0-9-]{36}$/.test(requestId)) return {ok: false};
  const {url, composers, send} = aiProviders[provider];
  const pendingKey = "wteAiPending:" + sourceTabId;
  const origin = new URL(url).origin;
  const source = await chrome.tabs.get(sourceTabId);
  const tab = await chrome.tabs.create({url, windowId: source.windowId, active: true});
  if (!tab.id) return {ok: false};
  await logAiStep(requestId, "ai.tab.opened", {provider, aiTabId: tab.id, promptChars: prompt.length});
  const deadline = Date.now() + 22000;
  let filled = false;
  let toggleClicked = false;
  let temporaryVerified = false;
  let serviceReady = false;
  while (Date.now() < deadline) {
    const current = await chrome.tabs.get(tab.id);
    if (current.status === "complete" && current.url) {
      const readiness = await inspectAiServiceTab(tab.id, provider);
      serviceReady = readiness.state === "ready";
      if (readiness.state === "login_required") {
        return {ok: false, tabId: tab.id, reason: "login_required"};
      }
      if (readiness.state !== "ready") {
        await new Promise(resolve => setTimeout(resolve, 400));
        continue;
      }
      if (!temporaryVerified) {
        const [{result: status}] = await chrome.scripting.executeScript({
          target: {tabId: tab.id}, func: checkTemporaryChat, args: [origin, provider, !toggleClicked],
        });
        if (status === "clicked") {
          toggleClicked = true;
          await logAiStep(requestId, "ai.temporary.toggle_clicked", {provider});
        }
        if (status !== "active") {
          await new Promise(resolve => setTimeout(resolve, 400));
          continue;
        }
        temporaryVerified = true;
        await logAiStep(requestId, "ai.temporary.verified", {provider});
      }
      if (!filled) {
        let result;
        try {
          [{result}] = await chrome.scripting.executeScript({
            target: {tabId: tab.id}, func: fillAiComposer, args: [origin, composers, prompt],
          });
        } catch {
          result = "waiting";
        }
        filled = result === "filled";
        if (filled || result !== "waiting") await logAiStep(requestId, "ai.composer." + result, {provider});
        if (!filled && result !== "waiting") break;
      }
      if (filled) {
        const [{result: sent}] = await chrome.scripting.executeScript({
          target: {tabId: tab.id}, func: clickAiSend, args: [origin, send, composers, prompt, provider],
        });
        if (sent) {
          await logAiStep(requestId, "ai.prompt.sent", {provider, promptChars: prompt.length});
          const pending = (await chrome.storage.session.get(pendingKey))[pendingKey];
          if (pending?.requestId === requestId) {
            await chrome.storage.session.set({[pendingKey]: {...pending, aiTabId: tab.id}});
          }
          return {ok: true, tabId: tab.id};
        }
      }
    }
    await new Promise(resolve => setTimeout(resolve, 400));
  }
  const reason = !serviceReady ? "service_unavailable" : !temporaryVerified ? "temporary_unverified"
    : filled ? "send_unavailable" : "composer_unavailable";
  await logAiStep(requestId, "ai.submit.blocked", {provider, reason});
  return {ok: false, tabId: tab.id, reason};
}

async function readAiReply({provider, tabId, requestId}) {
  if (!Object.hasOwn(aiProviders, provider) || !Number.isInteger(tabId)
      || !/^[a-f0-9-]{36}$/.test(requestId)) return {ok: false};
  const {url, replies, stop, prompts, replyBody} = aiProviders[provider];
  const origin = new URL(url).origin;
  const tab = await chrome.tabs.get(tabId);
  if (tab.status !== "complete") return {ok: true, busy: true};
  const [{result}] = await chrome.scripting.executeScript({
    target: {tabId}, func: inspectAiReply,
    args: [origin, replies, stop, prompts, requestId, replyBody, provider],
  });
  return result ? {ok: true, ...result} : {ok: false};
}
