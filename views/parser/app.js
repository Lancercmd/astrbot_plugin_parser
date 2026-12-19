import { setIcon } from "./icons.js";
import { setupPlatformManagement } from "./platform-management.js";
import { setupSamples } from "./samples.js";
import { action, bridge, byId, makeElement, safeUrl, t, translate } from "./ui.js";

const input = byId("source");
const status = byId("status");
const results = byId("results");
const resultContent = byId("result-content");
const imageDialog = byId("image-dialog");
const imageDownloadAction = byId("image-download-action");
const imageDownloadStatus = byId("image-download-status");
const expandedImage = byId("expanded-image");
const toast = byId("toast");
const parseButton = byId("parse-button");
const platformSearchButton = byId("platform-search-button");
const platformSearchResults = byId("platform-search-results");
const homeButton = byId("home-button");
let toastTimer;
let statusKey;
let locale;
let currentJob;
let busy = false;
let isComposing = false;
let inputText = "";
let resultData;
let media = [];
const mediaUpdates = [];
let selectedPlatform;
let searchKeyword = "";
let showingSearchCandidates = false;
let katexReady;
const searchCoverObserver = new IntersectionObserver((entries, observer) => {
  for (const { isIntersecting, target } of entries) {
    if (!isIntersecting) continue;
    observer.unobserve(target);
    bridge.apiGet("search/thumbnail", { id: target.dataset.thumbnailId })
      .then((preview) => {
        const url = mediaUrl(preview);
        if (url) target.src = url;
        else target.remove();
      })
      .catch(() => target.remove());
  }
});

function updateStatus(key, error = false) {
  statusKey = key;
  status.hidden = !key;
  status.dataset.error = String(error);
  status.textContent = key ? t(key) : "";
}

function notify(key) {
  toast.dataset.i18n = key;
  toast.textContent = t(key);
  toast.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toast.hidden = true; }, 2500);
}

async function copy(text) {
  try {
    try {
      await navigator.clipboard.writeText(text);
    } catch {
      const field = makeElement("textarea", "clipboard");
      const focused = document.activeElement;
      field.value = text;
      document.body.append(field);
      field.select();
      const copied = document.execCommand("copy");
      field.remove();
      focused?.focus();
      if (!copied) throw new Error("Clipboard unavailable");
    }
    return true;
  } catch {
    return false;
  }
}

function mediaUrl(item) {
  return item?.preview_status === "ready" && /^\/api\/v1\/files\/tokens\/[a-f0-9-]+$/i.test(item.url || "")
    ? item.url : "";
}

function localText(key, className) {
  const node = makeElement("p", className);
  node.dataset.i18n = key;
  return node;
}

function loadKatex() {
  katexReady ??= Promise.all([
    ["link", "href", "katex.min.css", "sha384-Pu5+C18nP5dwykLJOhd2U4Xen7rjScHN/qusop27hdd2drI+lL5KvX7YntvT8yew"],
    ["script", "src", "katex.min.js", "sha384-2B8pfmZZ6JlVoScJm/5hQfNS2TI/6hPqDZInzzPc8oHpN5SgeNOf4LzREO6p5YtZ"],
  ].map(([tag, attribute, filename, integrity]) => new Promise((resolve, reject) => {
    const asset = makeElement(tag);
    if (tag === "link") asset.rel = "stylesheet";
    asset[attribute] = `https://cdn.jsdelivr.net/npm/katex@0.16.27/dist/${filename}`;
    asset.integrity = integrity;
    asset.crossOrigin = "anonymous";
    asset.addEventListener("load", resolve, { once: true });
    asset.addEventListener("error", reject, { once: true });
    document.head.append(asset);
  })));
  return katexReady;
}

function renderMath(latex, displayMode, fallback) {
  const node = displayMode
    ? makeElement("div", "article-math", fallback)
    : makeElement("span", "", fallback);
  loadKatex().then(() => {
    if (node.isConnected) {
      window.katex.render(latex, node, { displayMode, trust: false, maxSize: 20 });
    }
  }).catch(() => { node.textContent = fallback; });
  return node;
}

function renderMedia(index, parent, stickerText = null) {
  const container = makeElement("div", stickerText === null ? "item" : "item comment-sticker-block");
  parent.append(container);
  const item = media[index];
  if (item.kind === "math") {
    container.append(renderMath(item.latex, item.display, item.text));
    return;
  }
  if (item.kind === "code") {
    container.classList.add("article-code-block");
    const pre = makeElement("pre", "article-code");
    const code = makeElement("code", "", item.text);
    if (item.language) code.dataset.language = item.language;
    pre.append(code);
    let resetIcon;
    const button = action("copyCode", "copy", async () => {
      if (!await copy(item.text)) {
        notify("copyFailed");
        return;
      }
      setIcon(button, "check");
      clearTimeout(resetIcon);
      resetIcon = setTimeout(() => setIcon(button, "copy"), 1500);
    });
    button.classList.add("article-code-copy");
    container.append(pre, button);
    return;
  }
  if (item.kind === "table") {
    const scroll = makeElement("div", "article-table-scroll");
    scroll.tabIndex = 0;
    const table = makeElement("table", "article-table");
    const heading = table.createTHead().insertRow();
    for (const text of item.headers) {
      const cell = makeElement("th", "", text);
      cell.scope = "col";
      heading.append(cell);
    }
    const body = table.createTBody();
    for (const cells of item.rows) {
      const row = body.insertRow();
      for (const text of cells) row.append(makeElement("td", "", text));
    }
    scroll.append(table);
    container.append(scroll);
    return;
  }
  if (item.inline_parts?.length) {
    const paragraph = makeElement("p", "copy");
    for (const part of item.inline_parts) {
      paragraph.append(typeof part === "string"
        ? part
        : renderMath(part.latex, false, `\\(${part.latex}\\)`));
    }
    container.append(paragraph);
    return;
  }
  if (item.text) container.append(makeElement("p", "copy", item.text));
  if (item.kind === "text") return;

  const fallback = stickerText === null ? null : makeElement("span", "", stickerText);
  const body = makeElement("figure", "media");
  if (fallback) {
    body.hidden = true;
    container.append(fallback);
  }
  container.append(body);
  let previousStatus;
  let previousPoster;
  let player;
  let preview;
  mediaUpdates.push(() => {
    const current = media[index];
    const url = mediaUrl(current);
    const cover = media[current.cover];
    const poster = item.kind === "video" ? mediaUrl(cover) : "";
    if (previousStatus !== current.status ||
        (current.status !== "ready" && previousPoster !== poster)) {
      previousStatus = current.status;
      previousPoster = poster;
      player = null;
      body.replaceChildren();
      if (fallback) {
        fallback.hidden = false;
        body.hidden = true;
        if (!url) return;
      }
      if (current.status !== "ready") {
        if (poster) {
          const image = makeElement("img");
          image.src = poster;
          image.alt = cover.alt || "";
          body.append(image);
        }
        body.append(localText(current.error || "loadingMedia", "status"));
        translate(body);
        return;
      }

      preview = localText("previewFailed", "status");
      preview.hidden = Boolean(url) || item.kind === "file";

      const job = currentJob;
      const download = action("download", "download", async () => {
        download.disabled = true;
        imageDownloadStatus.hidden = true;
        try {
          await bridge.download("media/download", { id: job, item: index }, current.name);
        } catch {
          if (imageDialog.open && imageDownloadAction.contains(download)) {
            imageDownloadStatus.hidden = false;
          } else {
            notify("downloadFailed");
          }
        } finally {
          download.disabled = false;
        }
      });
      if (url && item.kind === "image") {
        const expand = makeElement("button", "image-preview");
        expand.type = "button";
        expand.dataset.label = "preview";
        const image = makeElement("img");
        if (fallback) image.alt = stickerText;
        else if (item.alt) image.alt = item.alt;
        else image.dataset.label = "image";
        expand.append(image);
        expand.addEventListener("click", () => {
          imageDownloadStatus.hidden = true;
          imageDownloadAction.replaceChildren(download);
          expandedImage.src = url;
          expandedImage.alt = image.alt;
          translate(imageDownloadAction);
          imageDialog.showModal();
        });
        image.addEventListener("error", () => {
          if (fallback) {
            fallback.hidden = false;
            body.hidden = true;
            return;
          }
          preview.hidden = false;
          expand.hidden = true;
          body.append(download);
          translate(body);
        });
        if (fallback) {
          image.addEventListener("load", () => {
            fallback.hidden = true;
            body.hidden = false;
          });
        }
        image.src = url;
        body.append(expand);
      } else if (url && (item.kind === "video" || item.kind === "audio")) {
        player = makeElement(item.kind);
        player.controls = true;
        player.setAttribute("controlslist", "nodownload");
        if (item.kind === "video") player.playsInline = true;
        player.preload = "metadata";
        player.src = url;
        player.addEventListener("error", () => { preview.hidden = false; });
        const controls = makeElement("div", item.kind === "video" ? "media-controls video-controls" : "media-controls");
        controls.append(player, download);
        body.append(controls);
      }
      body.append(preview);
      if (!url || item.kind === "file") body.append(download);
      translate(body);
    }
    if (player?.tagName === "VIDEO") {
      if (poster && player.getAttribute("poster") !== poster) player.poster = poster;
    }
  });
}

function appendAvatar(parent, index) {
  if (Number.isInteger(index)) {
    const avatar = makeElement("img", "avatar");
    avatar.alt = "";
    avatar.hidden = true;
    mediaUpdates.push(() => {
      const url = mediaUrl(media[index]);
      if (url && avatar.getAttribute("src") !== url) {
        avatar.src = url;
        avatar.hidden = false;
      }
    });
    avatar.addEventListener("error", () => { avatar.hidden = true; });
    parent.append(avatar);
  }
}

function renderComment(comment) {
  const row = makeElement("li", "comment");
  const avatar = makeElement("span", "comment-avatar");
  avatar.setAttribute("aria-hidden", "true");
  setIcon(avatar, "user-round");
  appendAvatar(avatar, comment.avatar);
  const content = makeElement("div", "comment-content");
  row.append(avatar, content);
  if (comment.author) content.append(makeElement("strong", "comment-author", comment.author));

  const details = makeElement("div", "comment-details");
  if (comment.pinned) {
    const pin = makeElement("span", "comment-detail comment-pinned");
    setIcon(pin, "pin");
    pin.append(t("commentPinned"));
    details.append(pin);
  }
  if (comment.timestamp_display) {
    const date = new Date(comment.timestamp * 1000);
    let label = comment.timestamp_display;
    if (Array.isArray(label)) {
      const [amount, unit] = label;
      const numeric = unit === "day" && amount === 1 ? "auto" : "always";
      label = unit === "second" ? t("commentJustNow")
        : new Intl.RelativeTimeFormat(locale, { numeric }).format(-amount, unit);
    }
    const time = makeElement("time", "", label);
    time.title = date.toLocaleString(locale, { dateStyle: "medium", timeStyle: "short" });
    time.dateTime = date.toISOString();
    details.append(time);
  }
  const location = comment.location?.trim().replace(/^IP\s*属地\s*[:：]\s*/i, "");
  if (location) details.append(makeElement("span", "", location));
  const device = comment.device?.trim();
  if (device) details.append(makeElement("span", "", device));
  if (comment.author_liked) details.append(makeElement("span", "", t("commentAuthorLiked")));
  if (comment.reply_count > 0) {
    const label = t(comment.reply_count === 1 ? "commentOneReply" : "commentReplies");
    details.append(makeElement("span", "", label.replace("{count}", comment.reply_count.toLocaleString(locale))));
  }
  if (comment.like_count > 0) {
    const likes = makeElement("span", "comment-detail");
    setIcon(likes, "heart");
    likes.append(comment.like_count.toLocaleString(locale));
    likes.dataset.label = "commentLikes";
    likes.setAttribute("role", "group");
    details.append(likes);
  }

  const body = makeElement("div", "copy comment-copy");
  if (comment.reply_to) {
    body.append(makeElement("span", "comment-mention", "@" + comment.reply_to + " "));
  }
  if (comment.body?.length) {
    for (const part of comment.body) {
      if (!Number.isInteger(part.image)) {
        body.append(part.text);
        continue;
      }
      if (part.layout === "block") {
        renderMedia(part.image, body, part.text);
        continue;
      }
      const sticker = makeElement("img", "comment-sticker");
      sticker.alt = part.text;
      sticker.hidden = true;
      const fallback = makeElement("span", "", part.text);
      sticker.addEventListener("load", () => {
        sticker.hidden = false;
        fallback.hidden = true;
      });
      sticker.addEventListener("error", () => {
        sticker.hidden = true;
        fallback.hidden = false;
      });
      mediaUpdates.push(() => {
        const url = mediaUrl(media[part.image]);
        if (url && sticker.getAttribute("src") !== url) sticker.src = url;
      });
      body.append(sticker, fallback);
    }
  } else if (comment.text) {
    body.append(comment.text);
  }
  if (body.childNodes.length) content.append(body);
  if (comment.pictures?.length) {
    const pictures = makeElement("div", "comment-pictures");
    for (const index of comment.pictures) renderMedia(index, pictures);
    content.append(pictures);
  }
  if (details.childNodes.length) content.append(details);
  if (comment.replies?.length) {
    const replies = makeElement("ul", "comments-list comment-replies");
    for (const reply of comment.replies) replies.append(renderComment(reply));
    content.append(replies);
  }
  return row;
}

function renderResult(data, fallbackUrl = "") {
  const panel = makeElement("article", "result");
  const heading = makeElement("header", "result-heading");
  if (data.title) heading.append(makeElement("h2", "", data.title));
  const byline = makeElement("div", "byline");
  appendAvatar(byline, data.author?.avatar);
  if (data.author?.name) byline.append(makeElement("span", "", data.author.name));
  if (typeof data.timestamp === "number") {
    const date = new Date(data.timestamp * 1000);
    if (!Number.isNaN(date.getTime())) byline.append(makeElement("time", "", date.toLocaleString(locale)));
  }
  const original = safeUrl(data.url) || safeUrl(fallbackUrl.match(/https?:\/\/[^\s<>"'，。]+/)?.[0]);
  if (original) {
    const share = makeElement("span", "share-control");
    const feedback = makeElement("span", "share-feedback");
    feedback.setAttribute("role", "status");
    let feedbackTimer;
    const button = action("shareLink", "share-2", async () => {
      feedback.textContent = t(await copy(original) ? "copied" : "copyFailed");
      const { left, width } = share.getBoundingClientRect();
      const feedbackWidth = feedback.offsetWidth;
      const centeredLeft = left + (width - feedbackWidth) / 2;
      const maxLeft = document.documentElement.clientWidth - feedbackWidth - 8;
      feedback.style.left = `${Math.max(8, Math.min(centeredLeft, maxLeft)) - left}px`;
      clearTimeout(feedbackTimer);
      feedbackTimer = setTimeout(() => { feedback.textContent = ""; }, 2500);
    });
    share.append(button, feedback);
    byline.append(share);
  }
  if (byline.childNodes.length) heading.append(byline);

  panel.append(heading);
  const itemTexts = data.items.map((index) => media[index].text).filter(Boolean);
  if (data.text && !itemTexts.includes(data.text) && itemTexts.join("\n") !== data.text) {
    panel.append(makeElement("p", "copy", data.text));
  }
  const items = makeElement("div", "items");
  for (const index of data.items) renderMedia(index, items);
  if (data.items.length) panel.append(items);
  if (data.repost) {
    const repost = makeElement("section", "repost");
    const title = makeElement("h3");
    title.dataset.i18n = "repost";
    repost.append(title, renderResult(data.repost));
    panel.append(repost);
  }
  if (data.comments?.length) {
    const section = makeElement("section", "comments");
    section.setAttribute("aria-label", t("comments"));
    const commentHeading = makeElement("h3");
    const label = makeElement("span");
    label.dataset.i18n = "comments";
    commentHeading.append(label);
    if (Number.isInteger(data.comment_count)) {
      commentHeading.append(makeElement("span", "comment-count", data.comment_count.toLocaleString(locale)));
    }
    const list = makeElement("ul", "comments-list");
    for (const comment of data.comments) list.append(renderComment(comment));
    section.append(commentHeading, list);
    panel.append(section);
  }
  return panel;
}

function showResult() {
  if (showingSearchCandidates) return;
  mediaUpdates.length = 0;
  resultContent.replaceChildren(renderResult(resultData, inputText));
  translate(results);
}

function inferInputAction(text = input.value) {
  const value = text.trim();
  if (!value) return "none";
  if (
    /(?:https?:\/\/|www\.)\S+/i.test(value)
    || /(?:^|\s)[\w.-]+\.[a-z]{2,}(?:\/\S*)?/i.test(value)
    || /\b(?:BV[0-9a-z]{10}|av\d+|ac\d+|pid\d+|pixivid\d+)\b/i.test(value)
  ) {
    return "parse";
  }
  return selectedPlatform?.supports_search ? "search" : "none";
}

function updateInputActions() {
  const hasText = Boolean(input.value.trim());
  const defaultAction = inferInputAction();
  const supportsSearch = Boolean(selectedPlatform?.supports_search);
  parseButton.disabled = busy || !hasText;
  platformSearchButton.classList.toggle("is-unavailable", !supportsSearch);
  platformSearchButton.disabled = busy || !hasText || !supportsSearch;
  parseButton.classList.toggle("is-default", defaultAction === "parse");
  platformSearchButton.classList.toggle("is-default", defaultAction === "search");
  input.enterKeyHint = defaultAction === "search" ? "search" : "go";
}

function runDefaultAction() {
  const action = inferInputAction();
  if (action === "search") return searchInput();
  if (action === "parse") return parseInput(input.value);
}

async function parseInput(text, platform) {
  if (busy || !text.trim()) return;
  busy = true;
  samples.setBusy(true);
  updateInputActions();
  inputText = text.trim();
  platformSearchResults.hidden = true;
  resultContent.replaceChildren();
  resultData = undefined;
  mediaUpdates.length = 0;
  updateStatus("parsing");
  try {
    const payload = { text: inputText };
    if (platform) payload.platform = platform;
    const { id } = await bridge.apiPost("parse", payload);
    currentJob = id;
    while (true) {
      const state = await bridge.apiGet("result", { id });
      media = state.media;
      if (state.result && !resultData) {
        resultData = state.result;
        showResult();
      }
      for (const update of mediaUpdates) update();
      if (state.status === "failed" || state.status === "done") {
        updateStatus(state.error, Boolean(state.error));
        break;
      }
      updateStatus(state.status === "media" ? null : "parsing");
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
  } catch (error) {
    const key = ["invalidInput", "expiredResult", "busy", "unsupported"].includes(error?.message)
      ? error.message : "requestFailed";
    updateStatus(key, true);
  } finally {
    busy = false;
    samples.setBusy(false);
    updateInputActions();
  }
}

async function searchInput() {
  const keyword = input.value.trim();
  const platform = selectedPlatform;
  if (busy || !keyword || !platform?.supports_search) return;
  busy = true;
  samples.setBusy(true);
  updateInputActions();
  searchKeyword = "";
  showingSearchCandidates = true;
  searchCoverObserver.disconnect();
  platformSearchResults.hidden = false;
  resultContent.replaceChildren();
  platformSearchResults.replaceChildren(makeElement("p", "status", t("searching")));
  try {
    const items = await bridge.apiPost("search", {
      platform: platform.name,
      keyword,
    });
    if (selectedPlatform !== platform) return;
    searchKeyword = keyword;
    resultContent.replaceChildren();
    platformSearchResults.replaceChildren();
    if (!items.length) {
      platformSearchResults.append(makeElement("p", "status", t("noSearchResults")));
      return;
    }
    for (const item of items) {
      const button = makeElement("button", "search-result");
      button.type = "button";
      if (item.thumbnail || item.thumbnail_id) {
        const image = makeElement("img", "search-thumbnail");
        image.alt = "";
        image.loading = "lazy";
        button.append(image);
        if (item.thumbnail_id) {
          image.dataset.thumbnailId = item.thumbnail_id;
          image.addEventListener("error", () => image.remove(), { once: true });
          searchCoverObserver.observe(image);
        } else {
          image.src = item.thumbnail;
        }
      }
      const details = makeElement("span", "search-result-details");
      details.append(makeElement("span", "search-result-title", item.title));
      if (item.subtitle) details.append(makeElement("span", "search-result-subtitle", item.subtitle));
      button.append(details);
      button.addEventListener("click", () => {
        if (busy) return;
        platformSearchResults.hidden = true;
        input.value = item.url;
        showingSearchCandidates = false;
        homeButton.title = t("backToCandidates");
        homeButton.setAttribute("aria-label", homeButton.title);
        updateInputActions();
        parseInput(item.url, platform.name);
      });
      platformSearchResults.append(button);
    }
  } catch (error) {
    if (selectedPlatform !== platform) return;
    platformSearchResults.replaceChildren(
      makeElement("p", "status", t(error?.message === "unsupported" ? "unsupported" : "searchFailed")),
    );
  } finally {
    busy = false;
    samples.setBusy(false);
    updateInputActions();
  }
}

homeButton.addEventListener("click", () => {
  if (searchKeyword) {
    showingSearchCandidates = true;
    platformSearchResults.hidden = false;
    resultContent.replaceChildren();
    input.value = searchKeyword;
    homeButton.title = t("home");
    homeButton.setAttribute("aria-label", homeButton.title);
  } else if (!busy) {
    showingSearchCandidates = false;
    platformSearchResults.hidden = true;
    resultContent.replaceChildren();
    resultData = undefined;
    currentJob = undefined;
    mediaUpdates.length = 0;
    input.value = "";
    updateStatus(null);
  }
  updateInputActions();
  input.focus();
});

byId("parse-form").addEventListener("submit", (event) => {
  event.preventDefault();
  runDefaultAction();
});

parseButton.addEventListener("click", () => parseInput(input.value));
platformSearchButton.addEventListener("click", searchInput);

input.addEventListener("keydown", (event) => {
  if (event.key !== "Enter" || event.isComposing || event.keyCode === 229) return;
  event.preventDefault();
  if (!event.shiftKey) runDefaultAction();
});

const samples = setupSamples((text, platform) => {
  input.value = text.replace(/\r\n?|\n/g, " ");
  updateInputActions();
  return parseInput(text, platform);
}, (platform) => {
  selectedPlatform = platform;
  searchKeyword = "";
  showingSearchCandidates = false;
  searchCoverObserver.disconnect();
  platformSearchResults.hidden = true;
  updateInputActions();
});

const localizePlatformManagement = setupPlatformManagement(async () => {
  await samples.load();
  if (!busy && !resultData && (!statusKey || statusKey === "noPlatforms")) {
    updateStatus(samples.platform ? null : "noPlatforms");
  }
});

input.addEventListener("compositionstart", () => { isComposing = true; });
input.addEventListener("compositionend", () => {
  isComposing = false;
  updateInputActions();
});
input.addEventListener("input", (event) => {
  if (isComposing || event.isComposing) return;
  // Keep pasted share text on one line without joining a URL to adjacent words.
  const value = input.value;
  if (value.includes("\n")) input.setRangeText(value.replaceAll("\n", " "), 0, value.length, "preserve");
  updateInputActions();
});

for (const node of document.querySelectorAll("[data-icon]")) setIcon(node, node.dataset.icon);
for (const node of document.querySelectorAll("[data-close]")) {
  node.addEventListener("click", () => byId(node.dataset.close).close());
}
imageDialog.addEventListener("close", () => expandedImage.removeAttribute("src"));

await bridge.ready();
bridge.onContext((context) => {
  const nextLocale = context?.locale || "zh-CN";
  if (locale === nextLocale) return;
  locale = nextLocale;
  document.documentElement.lang = locale;
  document.title = t("title");
  translate();
  if (statusKey) status.textContent = t(statusKey);
  homeButton.title = searchKeyword && !showingSearchCandidates
    ? t("backToCandidates")
    : t("home");
  homeButton.setAttribute("aria-label", homeButton.title);
  if (resultData) {
    showResult();
    for (const update of mediaUpdates) update();
  }
  localizePlatformManagement();
  samples.localize();
  updateInputActions();
});
updateStatus("loading");
try {
  await samples.load();
  updateInputActions();
  updateStatus(samples.platform ? null : "noPlatforms");
} catch {
  updateStatus("requestFailed", true);
}
