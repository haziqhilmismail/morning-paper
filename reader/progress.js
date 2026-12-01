// Reading progress: a bar and the last position on articles, read counts on the editions list.
// Each reading session also goes to the server log (/read/log) for the curation (curate.sh).
(() => {
	const base = new URL(".", document.currentScript.src);
	const STORE = "paper-reading";
	const DAY = 864e5;
	let data = {};
	try { data = JSON.parse(localStorage.getItem(STORE)) || {}; } catch {}
	data.items ||= {};
	delete data.key; // from the sync key, which the session log replaced
	data.device ||= crypto.randomUUID ? crypto.randomUUID() : String(Math.random()).slice(2);
	const save = () => { try { localStorage.setItem(STORE, JSON.stringify(data)); } catch {} };
	for (const [id, it] of Object.entries(data.items)) if (Date.now() - (it.last || 0) > 60 * DAY) delete data.items[id];

	save();

	// One request per session: the server logs its address with the time, the device address and the browser.
	function send(it, page, seconds) {
		const q = new URLSearchParams({ e: page[1], a: page[2], t: it.title, s: seconds, p: it.progress, d: data.device });
		if ("body" in it) q.set("b", it.body);
		navigator.sendBeacon(new URL(`log?${q}`, base));
	}

	// Ratings stay in their own key, read again for each change: a page that the browser keeps in memory
	// would write old values over new ones. A rating is sent when the server answers 204, else it waits here.
	const RATINGS = "paper-ratings";
	let memory = {};
	const ratings = () => { try { return JSON.parse(localStorage.getItem(RATINGS)) || memory; } catch { return memory; } };
	const keep = (all) => {
		memory = Object.fromEntries(Object.entries(all).filter(([, it]) => Date.now() / 1000 - it.at < 180 * 86400));
		try { localStorage.setItem(RATINGS, JSON.stringify(memory)); } catch {}
	};
	async function flush() {
		for (const [u, { r, at, sent }] of Object.entries(ratings())) {
			if (sent) continue;
			try {
				const res = await fetch(new URL(`log?${new URLSearchParams({ u, r, at })}`, base), { method: "POST", keepalive: true });
				if (res.status !== 204) continue;
			} catch { break; }
			const all = ratings();
			if (all[u]?.at === at) keep({ ...all, [u]: { ...all[u], sent: true } });
		}
		dispatchEvent(new Event("rated"));
	}
	addEventListener("online", flush);
	addEventListener("pageshow", flush);
	addEventListener("visibilitychange", () => { if (!document.hidden) flush(); });

	// The article ends with paper:// links, which KOReader uses. Here they become buttons.
	// A rating from before Bad, Good and Great is a like or a dislike.
	const RATES = [["bad", "Bad", "dislike"], ["good", "Good", "like"], ["great", "Great"]];
	function rateButtons(box) {
		const url = new URLSearchParams(box.querySelector("a").getAttribute("href").split("?")[1]).get("u");
		const status = document.createElement("span");
		status.setAttribute("role", "status");
		const buttons = RATES.map(([value, name, old]) => {
			const b = document.createElement("button");
			b.type = "button";
			b.textContent = name;
			b.mine = () => { const r = ratings()[url]?.r; return r === value || (!!old && r === old); };
			b.addEventListener("click", () => {
				const all = ratings();
				keep({ ...all, [url]: { r: b.mine() ? "none" : value, at: Date.now() / 1000 } });
				show();
				flush();
			});
			return b;
		});
		const show = () => {
			const mine = ratings()[url];
			for (const b of buttons) b.setAttribute("aria-pressed", b.mine());
			status.textContent = !mine ? "" : !mine.sent ? "Saved here, not sent yet" : mine.r === "none" ? "Rating removed" : "Saved";
		};
		box.removeAttribute("style");
		box.replaceChildren(...buttons, status);
		addEventListener("rated", show);
		addEventListener("pageshow", show);
		show();
	}

	// The next page can take a moment to load, so mark the link that was tapped at once.
	addEventListener("click", (e) => {
		const a = e.target.closest?.("a[href]");
		if (a && a.origin === location.origin && !a.hash) a.classList.add("tapped");
	});
	// Going back restores the old page from memory, mark and all.
	addEventListener("pageshow", () => document.querySelectorAll(".tapped").forEach((a) => a.classList.remove("tapped")));

	// The article pages are XHTML, which ignores defer, so wait for the body.
	if (document.readyState === "loading") addEventListener("DOMContentLoaded", start);
	else start();

	function start() {
		const page = location.pathname.slice(base.pathname.length).match(/^([^/]+)\/(art_\d+)\.xhtml$/);
		if (page) {
			const it = (data.items[`${page[1]}/${page[2]}`] ||= {
				title: document.title.replace(/\s*\(\d+ min\)$/, ""), edition: page[1], seconds: 0, progress: 0, pos: 0,
			});
			const rate = [...document.querySelectorAll("main > .rate")].at(-1);
			if (rate?.querySelector("a")) rateButtons(rate);
			const bar = document.createElement("div");
			bar.className = "progress";
			document.body.append(bar);

			const measure = () => {
				const end = document.documentElement.scrollHeight - innerHeight;
				const now = end > 0 ? Math.min(100, Math.round((scrollY / end) * 100)) : 100;
				bar.style.transform = `scaleX(${now / 100})`;
				it.progress = Math.max(it.progress, now);
				// How far the screen came in the article itself: the list of other articles after it is often longer.
				if (rate) it.body = Math.max(it.body || 0, Math.min(100, Math.round(((scrollY + innerHeight) / (scrollY + rate.getBoundingClientRect().top)) * 100)));
				it.pos = end > 0 ? scrollY / end : 0;
				it.last = Date.now();
			};
			// Reopen at the last position, unless the article was read to the end.
			addEventListener("load", () => {
				if (it.pos > 0.02 && it.progress < 95) scrollTo(0, it.pos * (document.documentElement.scrollHeight - innerHeight));
				measure();
			});

			// Count only time when the page is visible and was used in the last minute, so an open tab does not count.
			let used = Date.now();
			let session = 0;
			let sent = "";
			const reached = () => `${it.progress} ${it.body}`;
			for (const e of ["scroll", "pointerdown", "keydown", "touchstart"]) addEventListener(e, () => { used = Date.now(); }, { passive: true });
			addEventListener("scroll", measure, { passive: true });
			setInterval(() => {
				if (document.hidden || Date.now() - used > 60e3) return;
				it.seconds += 5;
				session += 5;
				it.last = Date.now();
				save();
			}, 5e3);
			// Leaving the page or the app ends the session. A new session starts when the page shows again.
			const end = () => {
				save();
				if (session || reached() !== sent) send(it, page, session);
				session = 0;
				sent = reached();
			};
			addEventListener("visibilitychange", () => { if (document.hidden) end(); });
			addEventListener("pagehide", end);
			return;
		}

		if (document.body.classList.contains("home")) {
			for (const li of document.querySelectorAll(".editions li[data-edition]")) {
				const done = Object.values(data.items).filter((it) => it.edition === li.dataset.edition && it.progress >= 90).length;
				const note = document.createElement("small");
				note.className = "read-count";
				note.textContent = `${done} of ${li.dataset.total} read`;
				li.querySelector("span").append(note);
			}
		}
	}
})();
