from __future__ import annotations

import html


def render_studio_html(csrf_token: str) -> str:
    safe_token = html.escape(csrf_token, quote=True)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Heritage Short — Family Film Studio</title>
  <style>
    :root {{
      --bg: #faf6f0;
      --card: #fffdf9;
      --ink: #2c241e;
      --muted: #6b5b4d;
      --accent: #8b4513;
      --accent-soft: #f1e6d8;
      --border: #dfd3c3;
      --ok: #25603c;
      --err: #8f2424;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: Georgia, "Times New Roman", serif;
      background: var(--bg);
      color: var(--ink);
      line-height: 1.5;
    }}
    header {{
      background: var(--accent);
      color: #fffaf2;
      padding: 1.25rem 1.5rem;
    }}
    header h1 {{ margin: 0; font-size: 1.5rem; }}
    header p {{ margin: 0.25rem 0 0; font-size: 0.95rem; opacity: 0.92; }}
    main {{
      max-width: 980px;
      margin: 1.5rem auto;
      padding: 0 1rem 3rem;
      display: grid;
      gap: 1.25rem;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 1.15rem 1.25rem;
    }}
    h2 {{ margin-top: 0; font-size: 1.15rem; color: var(--accent); }}
    label {{ display: block; font-weight: 600; margin-bottom: 0.35rem; }}
    textarea, input[type="text"], select {{
      width: 100%;
      padding: 0.55rem 0.65rem;
      border: 1px solid var(--border);
      border-radius: 6px;
      font-family: inherit;
      font-size: 0.95rem;
      background: #fff;
      color: var(--ink);
    }}
    .row {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.65rem;
      margin-top: 0.75rem;
      align-items: center;
    }}
    button {{
      background: var(--accent);
      color: #fffaf2;
      border: none;
      border-radius: 6px;
      padding: 0.55rem 0.95rem;
      font-size: 0.95rem;
      cursor: pointer;
    }}
    button.secondary {{
      background: var(--accent-soft);
      color: var(--ink);
      border: 1px solid var(--border);
    }}
    pre {{
      background: #f5efe6;
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 0.75rem;
      overflow-x: auto;
      font-size: 0.85rem;
    }}
    .status-ok {{ color: var(--ok); font-weight: 600; }}
    .status-err {{ color: var(--err); font-weight: 600; }}
    @media (max-width: 768px) {{
      .row {{ flex-direction: column; align-items: stretch; }}
    }}
  </style>
</head>
<body>
  <header>
    <h1>Heritage Short — Family Film Studio</h1>
    <p>
      Local-first storyboard submission, review, approval, resource estimate, and media preview.
    </p>
  </header>
  <main>
    <section class="card" aria-labelledby="submit-heading">
      <h2 id="submit-heading">1. Submit a Family Story</h2>
      <label for="story-prompt">Story description or memory</label>
      <textarea id="story-prompt" rows="3" placeholder="Tell a short family memory..."></textarea>
      <div class="row">
        <button type="button" onclick="submitDraft()">Create Storyboard Draft</button>
      </div>
      <div id="draft-status" role="status" aria-live="polite"></div>
    </section>

    <section class="card" aria-labelledby="storyboard-heading">
      <h2 id="storyboard-heading">2. Select, Preview, Validate &amp; Approve Storyboard</h2>
      <label for="storyboard-select">Available storyboards</label>
      <select id="storyboard-select" onchange="loadStoryboard()"></select>
      <label for="storyboard-json" style="margin-top:0.75rem;">Storyboard JSON</label>
      <textarea
        id="storyboard-json"
        rows="10"
        style="font-family:monospace;font-size:0.82rem;"
      ></textarea>
      <div class="row">
        <button type="button" class="secondary" onclick="validateStoryboard()">Validate</button>
        <button type="button" class="secondary" onclick="saveStoryboard()">Save Edits</button>
        <button type="button" onclick="approveStoryboard()">Approve Draft</button>
        <button type="button" class="secondary" onclick="planStoryboard()">
          Preview Plan &amp; Resource Estimate
        </button>
      </div>
      <pre id="plan-output" aria-label="Validation and plan output"></pre>
    </section>

    <section class="card" aria-labelledby="run-heading">
      <h2 id="run-heading">3. Generate &amp; Preview Film</h2>
      <div class="row">
        <label><input type="checkbox" id="opt-keyframes" /> Use generated keyframes</label>
        <label><input type="checkbox" id="opt-videos" /> Use generated videos</label>
        <label><input type="checkbox" id="opt-music" /> Use generated music</label>
        <label><input type="checkbox" id="opt-final" /> Phase 3 dual-aspect final export</label>
      </div>
      <div class="row">
        <button type="button" onclick="startRun()">Start Run</button>
      </div>
      <pre id="run-output" aria-label="Run progress and outputs"></pre>
      <div id="media-previews"></div>
    </section>
  </main>

  <script>
    const CSRF = "{safe_token}";
    async function api(url, method="GET", body=null) {{
      const opts = {{ method, headers: {{ "X-Heritage-CSRF": CSRF }} }};
      if (body !== null) {{
        opts.headers["Content-Type"] = "application/json";
        opts.body = JSON.stringify(body);
      }}
      const res = await fetch(url, opts);
      const data = await res.json();
      if (!res.ok) throw new Error(data.message || data.detail || "Request failed");
      return data;
    }}
    async function refreshList(selectPath=null) {{
      const data = await api("/api/storyboards");
      const sel = document.getElementById("storyboard-select");
      sel.innerHTML = "";
      for (const item of data.storyboards) {{
        const opt = document.createElement("option");
        opt.value = item.path;
        opt.textContent = item.path + (item.approved === false ? " (unapproved draft)" : "");
        sel.appendChild(opt);
      }}
      if (selectPath) sel.value = selectPath;
      if (sel.value) await loadStoryboard();
    }}
    async function loadStoryboard() {{
      const path = document.getElementById("storyboard-select").value;
      const data = await api("/api/storyboards/detail?path=" + encodeURIComponent(path));
      document.getElementById("storyboard-json").value = JSON.stringify(data.storyboard, null, 2);
    }}
    async function submitDraft() {{
      const prompt = document.getElementById("story-prompt").value;
      try {{
        const data = await api("/api/drafts", "POST", {{ story_prompt: prompt }});
        document.getElementById("draft-status").textContent =
          "Created draft: " + data.draft_storyboard_path;
        await refreshList(data.draft_storyboard_path);
      }} catch (e) {{
        document.getElementById("draft-status").textContent = "Error: " + e.message;
      }}
    }}
    async function validateStoryboard() {{
      const path = document.getElementById("storyboard-select").value;
      try {{
        const data = await api("/api/storyboards/validate", "POST", {{ storyboard_path: path }});
        document.getElementById("plan-output").textContent = JSON.stringify(data, null, 2);
      }} catch (e) {{
        document.getElementById("plan-output").textContent = "Validation error: " + e.message;
      }}
    }}
    async function saveStoryboard() {{
      const path = document.getElementById("storyboard-select").value;
      try {{
        const content = JSON.parse(document.getElementById("storyboard-json").value);
        const data = await api("/api/storyboards/save", "POST", {{
          storyboard_path: path,
          storyboard: content
        }});
        document.getElementById("plan-output").textContent = JSON.stringify(data, null, 2);
      }} catch (e) {{
        document.getElementById("plan-output").textContent = "Save error: " + e.message;
      }}
    }}
    async function approveStoryboard() {{
      const path = document.getElementById("storyboard-select").value;
      try {{
        const data = await api("/api/drafts/approve", "POST", {{ storyboard_path: path }});
        document.getElementById("plan-output").textContent = JSON.stringify(data, null, 2);
        await refreshList(path);
      }} catch (e) {{
        document.getElementById("plan-output").textContent = "Approval error: " + e.message;
      }}
    }}
    async function planStoryboard() {{
      const path = document.getElementById("storyboard-select").value;
      try {{
        const data = await api("/api/plan", "POST", {{ storyboard_path: path }});
        document.getElementById("plan-output").textContent = JSON.stringify(data, null, 2);
      }} catch (e) {{
        document.getElementById("plan-output").textContent = "Plan error: " + e.message;
      }}
    }}
    async function startRun() {{
      const path = document.getElementById("storyboard-select").value;
      try {{
        const job = await api("/api/runs", "POST", {{
          storyboard_path: path,
          use_generated_keyframes: document.getElementById("opt-keyframes").checked,
          use_generated_videos: document.getElementById("opt-videos").checked,
          use_generated_music: document.getElementById("opt-music").checked,
          final_export: document.getElementById("opt-final").checked
        }});
        pollJob(job.job_id);
      }} catch (e) {{
        document.getElementById("run-output").textContent = "Run error: " + e.message;
      }}
    }}
    async function pollJob(jobId) {{
      const data = await api("/api/jobs/" + encodeURIComponent(jobId));
      document.getElementById("run-output").textContent = JSON.stringify(data, null, 2);
      if (data.status === "queued" || data.status === "running") {{
        setTimeout(() => pollJob(jobId), 1000);
      }} else if (data.status === "succeeded" && data.result) {{
        renderPreviews(data.result);
      }}
    }}
    function renderPreviews(result) {{
      const box = document.getElementById("media-previews");
      box.innerHTML = "";
      const paths = [];
      if (result.output_video_path) paths.push(result.output_video_path);
      if (result.exports) for (const p of Object.values(result.exports)) paths.push(p);
      for (const p of paths) {{
        const v = document.createElement("video");
        v.controls = true;
        v.style.maxWidth = "100%";
        v.src = "/api/artifacts?path=" + encodeURIComponent(p);
        box.appendChild(v);
      }}
    }}
    refreshList();
  </script>
</body>
</html>
"""
