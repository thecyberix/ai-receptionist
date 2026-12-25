/* Авела — landing page behaviour. No dependencies. */
(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const calls = Array.isArray(window.AVELA_DEMO_CALLS) ? window.AVELA_DEMO_CALLS : [];
  const CONTACT_EMAIL = "hello@avela.bg";

  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (char) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[char]));

  const fmtTime = (seconds) => {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
  };

  const shortBusiness = (name) => {
    const match = String(name || "").match(/„[^“]+“/);
    return match ? match[0] : String(name || "");
  };

  /* Swap an avatar image when a persona portrait is available; fall back to an initial. */
  const setAvatar = (container, src, initial) => {
    if (!container) return;
    const img = container.querySelector("img");
    if (img && src) {
      if (!img.getAttribute("src") || !img.src.endsWith(src)) img.src = src;
      img.alt = "";
      return;
    }
    container.textContent = initial;
  };

  /* Deterministic wave heights so the artwork looks the same on every visit. */
  function waveHeights(seedText, count, min = 16, max = 100) {
    let seed = 2166136261;
    for (let i = 0; i < seedText.length; i += 1) {
      seed ^= seedText.charCodeAt(i);
      seed = Math.imul(seed, 16777619);
    }
    let previous = 0.5;
    const random = () => {
      seed += 0x6d2b79f5;
      let t = seed;
      t = Math.imul(t ^ (t >>> 15), t | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
    const heights = [];
    for (let i = 0; i < count; i += 1) {
      const smooth = previous * 0.5 + random() * 0.5;
      previous = smooth;
      const envelope = 0.56 + 0.44 * Math.sin((Math.PI * (i + 0.5)) / count);
      const mixed = 0.28 + 0.72 * (smooth * 0.62 + random() * 0.38);
      heights.push(Math.round(min + (max - min) * mixed * envelope));
    }
    return heights;
  }

  function populateBars(container, heights, className = "") {
    if (!container) return [];
    const fragment = document.createDocumentFragment();
    heights.forEach((height, index) => {
      const bar = document.createElement("span");
      if (className) bar.className = className;
      bar.style.setProperty("--h", String(height));
      bar.style.setProperty("--i", String(index));
      fragment.appendChild(bar);
    });
    container.replaceChildren(fragment);
    return Array.from(container.children);
  }

  populateBars($(".voice-wave"), waveHeights("voice", 34, 18, 100));
  $$(".persona-card__wave").forEach((wave) => {
    populateBars(wave, waveHeights(wave.dataset.personaWave || "persona", 26, 20, 100));
  });

  /* ------------------------------------------------------------------------
     Header, mobile menu and scroll spy
     ------------------------------------------------------------------------ */
  function initHeader() {
    const header = $("#site-header");
    const toggle = $("#menu-toggle");
    const nav = $("#primary-nav");
    if (!header || !toggle || !nav) return;

    let ticking = false;
    const onScroll = () => {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(() => {
        header.classList.toggle("is-scrolled", window.scrollY > 18);
        ticking = false;
      });
    };
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });

    const setMenu = (open) => {
      toggle.setAttribute("aria-expanded", String(open));
      toggle.setAttribute("aria-label", open ? "Затвори менюто" : "Отвори менюто");
      nav.classList.toggle("is-open", open);
      document.body.classList.toggle("menu-open", open);
    };
    toggle.addEventListener("click", () => setMenu(toggle.getAttribute("aria-expanded") !== "true"));
    nav.addEventListener("click", (event) => {
      if (event.target.closest("a")) setMenu(false);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && toggle.getAttribute("aria-expanded") === "true") {
        setMenu(false);
        toggle.focus();
      }
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 980) setMenu(false);
    });

    const links = $$("a[data-nav]", nav);
    const sections = links
      .map((link) => ({ link, section: $(link.getAttribute("href")) }))
      .filter((item) => item.section);
    if (!("IntersectionObserver" in window) || !sections.length) return;

    const visible = new Map();
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) visible.set(entry.target.id, entry.intersectionRatio);
          else visible.delete(entry.target.id);
        });
        let currentId = "";
        let best = 0;
        sections.forEach(({ section }) => {
          const ratio = visible.get(section.id) || 0;
          if (ratio > best) {
            best = ratio;
            currentId = section.id;
          }
        });
        if (!currentId) return;
        links.forEach((link) => {
          if (link.getAttribute("href") === `#${currentId}`) link.setAttribute("aria-current", "true");
          else link.removeAttribute("aria-current");
        });
      },
      { rootMargin: "-32% 0px -52% 0px", threshold: [0, 0.05, 0.2, 0.5, 0.8] },
    );
    sections.forEach(({ section }) => observer.observe(section));
  }

  /* ------------------------------------------------------------------------
     Reveal on scroll
     ------------------------------------------------------------------------ */
  function initReveal() {
    const items = $$(".reveal");
    if (!items.length) return;
    if (reduceMotion || !("IntersectionObserver" in window)) {
      items.forEach((item) => item.classList.add("is-visible"));
      return;
    }
    const observer = new IntersectionObserver(
      (entries, obs) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.1, rootMargin: "0px 0px -6% 0px" },
    );
    items.forEach((item) => observer.observe(item));
  }

  /* ------------------------------------------------------------------------
     Hero call card: gentle rotation through the four demo scenarios
     ------------------------------------------------------------------------ */
  function initHero() {
    const card = $("#hero-card");
    const wave = $("#hero-wave");
    if (!card || !wave) return;

    populateBars(wave, waveHeights("hero-wave", 42, 14, 100));
    window.setTimeout(() => card.classList.add("is-talking"), reduceMotion ? 0 : 700);

    if (!calls.length) return;
    const quote = $("#hero-quote");
    const result = $("#hero-result");
    const business = $("#hero-business");
    const avatar = $("#hero-avatar");
    const persona = $("#hero-persona");
    const timer = $("#hero-timer");
    const quoteBox = quote.closest(".call-card__quote");
    const resultBox = result.closest(".call-card__result");

    let index = 0;
    let seconds = 42;
    let switching = false;

    const render = (call) => {
      card.dataset.theme = call.theme;
      quote.textContent = call.heroQuote;
      result.textContent = call.result;
      business.textContent = call.business;
      setAvatar(avatar, call.avatar, call.assistantInitial);
      persona.textContent = call.name;
    };
    render(calls[0]);

    if (reduceMotion) return;

    window.setInterval(() => {
      if (document.hidden) return;
      seconds += 1;
      timer.textContent = fmtTime(seconds);
    }, 1000);

    window.setInterval(() => {
      if (document.hidden || switching) return;
      switching = true;
      quoteBox.classList.add("is-switching");
      resultBox.classList.add("is-switching");
      window.setTimeout(() => {
        index = (index + 1) % calls.length;
        render(calls[index]);
        seconds = 42;
        timer.textContent = fmtTime(seconds);
        quoteBox.classList.remove("is-switching");
        resultBox.classList.remove("is-switching");
        switching = false;
      }, 300);
    }, 7000);
  }

  /* ------------------------------------------------------------------------
     Demo studio: tabs, audio player, waveform, transcript
     ------------------------------------------------------------------------ */
  function initStudio() {
    const studio = $("#studio");
    if (!studio) return;

    const tabs = $$(".call-tab", studio);
    const audio = $("#demo-audio");
    const playBtn = $("#player-play");
    const backBtn = $("#player-back");
    const speedBtn = $("#player-speed");
    const seek = $("#player-seek");
    const wave = $("#player-wave");
    const currentEl = $("#player-current");
    const durationEl = $("#player-duration");
    const hintEl = $("#player-hint");
    const statusEl = $("#transcript-status");
    const transcript = $("#transcript");
    const stage = $("#demo-stage");

    const els = {
      avatar: $("#stage-avatar"),
      industry: $("#stage-industry"),
      title: $("#stage-title"),
      business: $("#stage-business"),
      result: $("#stage-result-text"),
      summary: $("#stage-summary"),
      tags: $("#stage-tags"),
    };
    if (!audio || !playBtn || !wave || !transcript || !stage) return;

    if (!calls.length) {
      transcript.innerHTML = '<p class="stage__summary">Демо записите не са заредени. Презаредете страницата или ни пишете на hello@avela.bg.</p>';
      return;
    }

    const byId = new Map(calls.map((call) => [call.id, call]));
    const speeds = [1, 1.25, 1.5];
    const state = {
      call: null,
      bars: [],
      lineEls: [],
      activeLine: -1,
      speedIndex: 0,
      seeking: false,
      playing: false,
      ended: false,
      error: false,
    };

    const HINTS = {
      idle: "Натиснете ▷",
      playing: "Слушате разговора",
      paused: "На пауза",
      ended: "Разговорът приключи. Можете да го чуете отново.",
      error: "Аудиото не можа да се зареди. Презаредете страницата.",
    };

    function setVisualState() {
      playBtn.classList.toggle("is-playing", state.playing);
      playBtn.setAttribute("aria-label", state.playing ? "Пауза" : "Пусни разговора");
      wave.parentElement.style.pointerEvents = "";
      if (state.error) {
        hintEl.textContent = HINTS.error;
        statusEl.textContent = "Грешка при зареждане";
        return;
      }
      if (state.playing) {
        hintEl.textContent = HINTS.playing;
        statusEl.textContent = "Възпроизвежда се";
      } else if (state.ended) {
        hintEl.textContent = HINTS.ended;
        statusEl.textContent = "Край на записа";
      } else if (audio.currentTime > 0.05) {
        hintEl.textContent = HINTS.paused;
        statusEl.textContent = "На пауза";
      } else {
        hintEl.textContent = HINTS.idle;
        statusEl.textContent = "Предварителен запис";
      }
    }

    function duration() {
      if (Number.isFinite(audio.duration) && audio.duration > 0) return audio.duration;
      return Number(state.call?.duration) || 0;
    }

    function setActiveLine(index, forceScroll = false) {
      if (index === state.activeLine) {
        return;
      }
      if (state.activeLine >= 0 && state.lineEls[state.activeLine]) {
        state.lineEls[state.activeLine].classList.remove("is-active");
        state.lineEls[state.activeLine].removeAttribute("aria-current");
      }
      state.activeLine = index;
      const line = state.lineEls[index];
      if (!line) return;
      line.classList.add("is-active");
      line.setAttribute("aria-current", "true");
      if ((state.playing || forceScroll) && !reduceMotion) {
        const containerRect = transcript.getBoundingClientRect();
        const lineRect = line.getBoundingClientRect();
        const target = transcript.scrollTop + (lineRect.top - containerRect.top) - (transcript.clientHeight - lineRect.height) / 2;
        transcript.scrollTo({ top: Math.max(0, target), behavior: "smooth" });
      } else if (state.playing || forceScroll) {
        const containerRect = transcript.getBoundingClientRect();
        const lineRect = line.getBoundingClientRect();
        transcript.scrollTop += lineRect.top - containerRect.top - (transcript.clientHeight - lineRect.height) / 2;
      }
    }

    function updateProgress(force = false) {
      if (state.seeking && !force) return;
      const total = duration() || 1;
      const time = Math.min(Math.max(0, audio.currentTime || 0), total);
      const progress = total ? time / total : 0;
      const percent = Math.min(100, Math.max(0, progress * 100));

      if (!state.seeking || force) {
        seek.value = percent.toFixed(2);
        currentEl.textContent = fmtTime(time);
      }

      const played = Math.round(progress * state.bars.length) - 1;
      state.bars.forEach((bar, index) => {
        bar.classList.toggle("is-played", index <= played);
        bar.classList.toggle("is-current", state.playing && index === played);
      });

      if (!state.call) return;
      const lines = state.call.transcript;
      if (state.ended || time >= total - 0.08) {
        setActiveLine(lines.length - 1);
        return;
      }
      let active = -1;
      for (let i = 0; i < lines.length; i += 1) {
        if (time + 0.05 >= lines[i].start) active = i;
        else break;
      }
      setActiveLine(active);
    }

    function buildTranscript(call) {
      const fragment = document.createDocumentFragment();
      const lineEls = [];
      call.transcript.forEach((line, index) => {
        const button = document.createElement("button");
        button.type = "button";
        button.className = `line line--${line.speaker}`;
        button.dataset.start = String(line.start);
        button.dataset.index = String(index);

        const avatar = document.createElement("span");
        avatar.className = "line__avatar";
        avatar.setAttribute("aria-hidden", "true");
        if (line.speaker === "assistant" && call.avatar) {
          const portrait = document.createElement("img");
          portrait.src = call.avatar;
          portrait.alt = "";
          portrait.width = 60;
          portrait.height = 60;
          portrait.loading = "lazy";
          avatar.appendChild(portrait);
        } else {
          avatar.textContent = line.speaker === "assistant" ? call.assistantInitial : "К";
        }

        const body = document.createElement("span");
        body.className = "line__body";

        const meta = document.createElement("span");
        meta.className = "line__meta";
        const who = document.createElement("strong");
        who.textContent = line.speaker === "assistant" ? call.name : "Обаждащ се";
        const time = document.createElement("time");
        time.textContent = fmtTime(line.start);
        meta.append(who, time);

        const text = document.createElement("span");
        text.className = "line__text";
        text.textContent = line.text;

        body.append(meta, text);
        button.append(avatar, body);
        fragment.appendChild(button);
        lineEls.push(button);
      });
      transcript.replaceChildren(fragment);
      transcript.scrollTop = 0;
      return lineEls;
    }

    function loadCall(id) {
      const call = byId.get(id);
      if (!call) return;

      audio.pause();
      state.call = call;
      state.ended = false;
      state.error = false;
      state.playing = false;
      state.seeking = false;
      state.activeLine = -1;

      studio.dataset.theme = call.theme;
      stage.setAttribute("aria-labelledby", `tab-${call.id}`);

      setAvatar(els.avatar, call.avatar, call.assistantInitial);
      els.industry.textContent = call.industry;
      els.title.innerHTML = `${esc(call.name)} <span class="stage__dot">·</span> <span>${esc(shortBusiness(call.business))}</span>`;
      els.result.textContent = call.result;
      els.summary.textContent = call.summary;
      els.tags.replaceChildren(
        ...call.highlights.map((highlight) => {
          const item = document.createElement("li");
          item.textContent = highlight;
          return item;
        }),
      );

      state.bars = populateBars(wave, waveHeights(call.id, 56, 16, 100), "wave-bar");
      state.lineEls = buildTranscript(call);

      tabs.forEach((tab) => {
        const active = tab.dataset.call === call.id;
        tab.classList.toggle("is-active", active);
        tab.setAttribute("aria-selected", String(active));
        tab.tabIndex = active ? 0 : -1;
      });
      const activeTab = tabs.find((tab) => tab.dataset.call === call.id);
      if (activeTab && window.matchMedia("(max-width: 640px)").matches) {
        const tabsWrap = activeTab.parentElement;
        const target = activeTab.offsetLeft - (tabsWrap.clientWidth - activeTab.offsetWidth) / 2;
        tabsWrap.scrollTo({ left: Math.max(0, target), behavior: reduceMotion ? "auto" : "smooth" });
      }

      currentEl.textContent = "0:00";
      durationEl.textContent = fmtTime(call.duration);
      seek.value = "0";
      const speed = speeds[state.speedIndex];
      audio.defaultPlaybackRate = speed;
      audio.src = call.audio;
      audio.load();
      // load() resets playbackRate to defaultPlaybackRate in some browsers;
      // set both explicitly so the chosen speed survives a call switch.
      audio.playbackRate = speed;
      setVisualState();
    }

    function cycleSpeed() {
      state.speedIndex = (state.speedIndex + 1) % speeds.length;
      const speed = speeds[state.speedIndex];
      audio.defaultPlaybackRate = speed;
      audio.playbackRate = speed;
      speedBtn.textContent = `${String(speed).replace(".", ",")}×`;
      speedBtn.setAttribute("aria-label", `Скорост на възпроизвеждане: ${String(speed).replace(".", ",")} пъти`);
    }

    /* Controls */
    playBtn.addEventListener("click", () => {
      if (state.error || !state.call) return;
      if (state.playing) {
        audio.pause();
        return;
      }
      if (state.ended || audio.ended) {
        audio.currentTime = 0;
        state.ended = false;
        setActiveLine(-1);
      }
      const promise = audio.play();
      if (promise && typeof promise.catch === "function") {
        promise.catch(() => {
          state.playing = false;
          state.error = true;
          setVisualState();
        });
      }
    });

    backBtn.addEventListener("click", () => {
      if (!state.call) return;
      audio.currentTime = Math.max(0, (audio.currentTime || 0) - 10);
      if (state.ended) {
        state.ended = false;
        state.playing = false;
      }
      updateProgress(true);
    });

    speedBtn.addEventListener("click", cycleSpeed);

    seek.addEventListener("input", () => {
      state.seeking = true;
      const total = duration();
      const percent = Number(seek.value) || 0;
      const time = (percent / 100) * total;
      currentEl.textContent = fmtTime(time);
      if (Number.isFinite(audio.duration) && audio.duration > 0) {
        audio.currentTime = Math.min(audio.duration, time);
      }
      const played = Math.round((percent / 100) * state.bars.length) - 1;
      state.bars.forEach((bar, index) => {
        bar.classList.toggle("is-played", index <= played);
        bar.classList.toggle("is-current", false);
      });
    });
    seek.addEventListener("change", () => {
      state.seeking = false;
      if (state.ended && (audio.currentTime || 0) < (duration() || 0) - 0.1) {
        state.ended = false;
        setVisualState();
      }
      updateProgress(true);
    });

    transcript.addEventListener("click", (event) => {
      const line = event.target.closest(".line");
      if (!line || !state.call) return;
      const start = Number(line.dataset.start) || 0;
      state.ended = false;
      if (Number.isFinite(audio.duration) && audio.duration > 0) audio.currentTime = Math.min(audio.duration, start + 0.02);
      setActiveLine(Number(line.dataset.index), true);
      const promise = audio.play();
      if (promise && typeof promise.catch === "function") {
        promise.catch(() => {
          state.playing = false;
          state.error = true;
          setVisualState();
        });
      }
    });

    tabs.forEach((tab, tabIndex) => {
      tab.addEventListener("click", () => {
        if (state.call?.id === tab.dataset.call) return;
        loadCall(tab.dataset.call);
      });
      tab.addEventListener("keydown", (event) => {
        const keys = ["ArrowRight", "ArrowDown", "ArrowLeft", "ArrowUp", "Home", "End"];
        if (!keys.includes(event.key)) return;
        event.preventDefault();
        let next = tabIndex;
        if (event.key === "ArrowRight" || event.key === "ArrowDown") next = (tabIndex + 1) % tabs.length;
        if (event.key === "ArrowLeft" || event.key === "ArrowUp") next = (tabIndex - 1 + tabs.length) % tabs.length;
        if (event.key === "Home") next = 0;
        if (event.key === "End") next = tabs.length - 1;
        const target = tabs[next];
        target.focus();
        if (state.call?.id !== target.dataset.call) loadCall(target.dataset.call);
      });
    });

    /* Audio events */
    audio.addEventListener("loadedmetadata", () => {
      if (Number.isFinite(audio.duration) && audio.duration > 0) durationEl.textContent = fmtTime(audio.duration);
      updateProgress(true);
    });
    audio.addEventListener("play", () => {
      state.playing = true;
      state.ended = false;
      state.error = false;
      setVisualState();
      updateProgress(true);
    });
    audio.addEventListener("pause", () => {
      state.playing = false;
      if (!state.ended) setVisualState();
      updateProgress(true);
    });
    audio.addEventListener("ended", () => {
      state.playing = false;
      state.ended = true;
      seek.value = "100";
      currentEl.textContent = fmtTime(duration());
      state.bars.forEach((bar) => {
        bar.classList.add("is-played");
        bar.classList.remove("is-current");
      });
      setActiveLine(state.lineEls.length - 1);
      setVisualState();
    });
    audio.addEventListener("timeupdate", () => updateProgress());
    audio.addEventListener("error", () => {
      if (!state.call) return;
      state.playing = false;
      state.error = true;
      setVisualState();
    });

    // Initialise with the first call (keeps the server-rendered fallback in sync).
    const initial = calls.find((call) => call.id === tabs.find((tab) => tab.classList.contains("is-active"))?.dataset.call) || calls[0];
    loadCall(initial.id);
    speedBtn.textContent = "1×";
    speedBtn.setAttribute("aria-label", "Скорост на възпроизвеждане: 1 път");

    // Persona cards: jump to the matching demo, select it and start playing.
    $$("[data-demo-open]").forEach((button) => {
      button.addEventListener("click", () => {
        const id = button.dataset.demoOpen;
        if (!id || !byId.has(id)) return;
        loadCall(id);
        const demos = $("#demos");
        if (demos) demos.scrollIntoView({ behavior: reduceMotion ? "auto" : "smooth", block: "start" });
        const promise = audio.play();
        if (promise && typeof promise.catch === "function") {
          promise.catch(() => {
            state.playing = false;
            state.error = true;
            setVisualState();
          });
        }
      });
    });
  }

  /* ------------------------------------------------------------------------
     Lost-calls calculator
     ------------------------------------------------------------------------ */
  function initCalculator() {
    const callsInput = $("#calc-calls");
    const missedInput = $("#calc-missed");
    const valueInput = $("#calc-value");
    if (!callsInput || !missedInput || !valueInput) return;

    const callsOut = $("#calc-calls-out");
    const missedOut = $("#calc-missed-out");
    const valueOut = $("#calc-value-out");
    const lostCallsEl = $("#calc-lost-calls");
    const lostRevenueEl = $("#calc-lost-revenue");
    const number = new Intl.NumberFormat("bg-BG");
    const WORK_DAYS = 22;

    const fill = (input) => {
      const min = Number(input.min);
      const max = Number(input.max);
      const percent = ((Number(input.value) - min) / (max - min)) * 100;
      input.style.setProperty("--fill", `${percent}%`);
    };

    const formatMoney = (amount) => `${number.format(amount)}\u00a0€`;

    const update = () => {
      const dailyCalls = Number(callsInput.value);
      const missedShare = Number(missedInput.value) / 100;
      const clientValue = Number(valueInput.value);
      const lostCalls = Math.round(dailyCalls * missedShare * WORK_DAYS);
      const lostRevenue = Math.round(lostCalls * clientValue);

      callsOut.textContent = number.format(dailyCalls);
      missedOut.textContent = `${number.format(Number(missedInput.value))}%`;
      valueOut.textContent = formatMoney(clientValue);
      lostCallsEl.textContent = number.format(lostCalls);
      const revenueText = formatMoney(lostRevenue);
      lostRevenueEl.textContent = revenueText;
      lostRevenueEl.classList.toggle("is-compact", revenueText.length > 9);
      [callsInput, missedInput, valueInput].forEach(fill);
    };

    [callsInput, missedInput, valueInput].forEach((input) => input.addEventListener("input", update));
    update();
  }

  /* ------------------------------------------------------------------------
     FAQ: one open item at a time
     ------------------------------------------------------------------------ */
  function initFaq() {
    const items = $$(".faq__item");
    items.forEach((item) => {
      item.addEventListener("toggle", () => {
        if (!item.open) return;
        items.forEach((other) => {
          if (other !== item && other.open) other.open = false;
        });
      });
    });
  }

  /* ------------------------------------------------------------------------
     Contact form
     ------------------------------------------------------------------------ */
  function initContactForm() {
    const form = $("#contact-form");
    if (!form) return;
    const submit = $("#contact-submit");
    const label = $(".btn__label", submit);
    const status = $("#form-status");
    const fields = {
      name: $("#name"),
      business: $("#business"),
      contact: $("#contact-detail"),
      message: $("#message"),
    };
    const defaultLabel = label.textContent;

    const emailLink = $("#contact-email-link");
    if (emailLink) {
      emailLink.href = `mailto:${CONTACT_EMAIL}`;
      emailLink.textContent = CONTACT_EMAIL;
    }

    const setStatus = (message, type = "") => {
      status.textContent = message;
      status.className = `contact-form__status${message ? ` is-visible is-${type}` : ""}`;
    };
    const markInvalid = (field, invalid) => {
      field.classList.toggle("is-invalid", invalid);
      if (invalid) field.setAttribute("aria-invalid", "true");
      else field.removeAttribute("aria-invalid");
    };
    Object.values(fields).forEach((field) => {
      field.addEventListener("input", () => markInvalid(field, false));
    });

    const validate = () => {
      let firstInvalid = null;
      const required = [
        [fields.name, "Моля, кажете как се казвате."],
        [fields.business, "Моля, посочете вашия бизнес."],
        [fields.contact, "Моля, оставете телефон или имейл за връзка."],
      ];
      required.forEach(([field, message]) => {
        const empty = !field.value.trim();
        markInvalid(field, empty);
        if (empty && !firstInvalid) firstInvalid = { field, message };
      });

      const contactValue = fields.contact.value.trim();
      const looksLikeEmail = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/.test(contactValue);
      const digits = contactValue.replace(/\D/g, "");
      if (!firstInvalid && contactValue && !looksLikeEmail && digits.length < 5) {
        markInvalid(fields.contact, true);
        firstInvalid = { field: fields.contact, message: "Моля, въведете валиден телефон или имейл." };
      }
      if (firstInvalid) {
        setStatus(firstInvalid.message, "error");
        firstInvalid.field.focus();
        return null;
      }
      return {
        name: fields.name.value.trim(),
        business: fields.business.value.trim(),
        contact: contactValue,
        message: fields.message.value.trim(),
      };
    };

    const buildMailto = (payload) => {
      const subject = `Запитване за Авела — ${payload.business}`;
      const body = [
        `Име: ${payload.name}`,
        `Бизнес: ${payload.business}`,
        `Телефон или имейл: ${payload.contact}`,
        "",
        payload.message || "Искам да науча повече за Авела.",
      ].join("\n");
      return `mailto:${CONTACT_EMAIL}?subject=${encodeURIComponent(subject)}&body=${encodeURIComponent(body)}`;
    };

    const openMailtoFallback = (payload, reason) => {
      window.location.href = buildMailto(payload);
      setStatus(
        `${reason} Отворихме вашия имейл клиент с готово съобщение. Ако не се отвори, пишете ни на ${CONTACT_EMAIL}.`,
        "info",
      );
    };

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      markInvalid(fields.name, false);
      markInvalid(fields.business, false);
      markInvalid(fields.contact, false);

      // Honeypot: real people never fill this hidden field.
      if (form.elements.website && form.elements.website.value.trim()) {
        form.classList.add("is-sent");
        submit.disabled = true;
        label.textContent = "Запитването е изпратено ✓";
        setStatus("Благодарим! Ще се свържем с вас до 1 работен ден.", "success");
        return;
      }

      const payload = validate();
      if (!payload) return;

      if (window.location.protocol === "file:") {
        openMailtoFallback(payload, "Тази страница е отворена като файл, затова формата не може да изпрати запитването директно.");
        return;
      }

      const originalLabel = defaultLabel;
      submit.disabled = true;
      label.textContent = "Изпращаме…";
      setStatus("", "");

      const controller = new AbortController();
      const timeout = window.setTimeout(() => controller.abort(), 10000);
      try {
        const response = await fetch("/api/contact", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...payload, source: "website" }),
          signal: controller.signal,
        });
        window.clearTimeout(timeout);
        if (!response.ok) {
          let code = "";
          try {
            const data = await response.json();
            code = data && data.error ? String(data.error) : "";
          } catch {
            code = "";
          }
          throw new Error(code || `http_${response.status}`);
        }
        const data = await response.json().catch(() => ({}));
        form.classList.add("is-sent");
        label.textContent = "Запитването е изпратено ✓";
        setStatus(
          data.message || `Благодарим, ${payload.name.split(/\s+/)[0]}! Получихме запитването ви и ще се свържем с вас до 1 работен ден.`,
          "success",
        );
      } catch (error) {
        window.clearTimeout(timeout);
        submit.disabled = false;
        label.textContent = originalLabel;
        const reason =
          error && error.name === "AbortError"
            ? "Връзката се забави твърде дълго."
            : "Формата не можа да се изпрати директно.";
        openMailtoFallback(payload, reason);
      }
    });
  }

  function initMisc() {
    const year = $("#year");
    if (year) year.textContent = String(new Date().getFullYear());
  }

  function init() {
    initHeader();
    initReveal();
    initHero();
    initStudio();
    initCalculator();
    initFaq();
    initContactForm();
    initMisc();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init);
  else init();
})();
