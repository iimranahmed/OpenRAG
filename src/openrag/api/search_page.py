"""A small search page served at GET / by the API (spec 012, first slice of #12).

Plain HTML + inline script, no framework or build step. The page is only a client of
POST /v1/search: it sends the caller's dev-mode identity headers and renders whatever
that endpoint returns. Chunk content is written with textContent (never innerHTML), so
HTML in indexed content is shown as text and cannot run.
"""

from __future__ import annotations

SEARCH_PAGE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>OpenRAG search</title>
<style>
  :root { color-scheme: light; }
  body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 52rem;
         padding: 0 1rem; color: #1c1c1c; background: #fff; }
  h1 { font-size: 1.4rem; }
  form { display: grid; gap: .5rem; margin-bottom: 1.5rem; }
  label { font-size: .85rem; color: #444; }
  input { padding: .5rem; font-size: 1rem; border: 1px solid #bbb; border-radius: 4px; }
  .row { display: flex; gap: .5rem; flex-wrap: wrap; }
  .row > div { flex: 1 1 12rem; }
  button { padding: .5rem 1rem; font-size: 1rem; cursor: pointer; }
  .result { border-top: 1px solid #ddd; padding: .75rem 0; }
  .result h2 { font-size: 1rem; margin: 0 0 .25rem; }
  .meta { font-size: .8rem; color: #666; margin-bottom: .25rem; }
  .snippet { white-space: pre-wrap; }
  .error { color: #a00; }
  .empty { color: #555; }
</style>
</head>
<body>
<h1>OpenRAG search</h1>
<form id="search-form">
  <div>
    <label for="query">Question</label>
    <input id="query" name="query" type="text" required autocomplete="off" style="width: 100%">
  </div>
  <div class="row">
    <div>
      <label for="user">User (dev identity, optional)</label>
      <input id="user" name="user" type="text" autocomplete="off" style="width: 100%">
    </div>
    <div>
      <label for="groups">Groups (comma-separated, optional)</label>
      <input id="groups" name="groups" type="text" autocomplete="off" style="width: 100%">
    </div>
  </div>
  <div><button type="submit">Search</button></div>
</form>
<p class="meta">The API's interactive docs are at <a href="/docs">/docs</a>.</p>
<noscript><p class="error">Search on this page needs JavaScript.</p></noscript>
<div id="status" class="meta"></div>
<div id="results"></div>
<script>
(function () {
  var form = document.getElementById("search-form");
  var statusEl = document.getElementById("status");
  var resultsEl = document.getElementById("results");

  function clear(node) { while (node.firstChild) { node.removeChild(node.firstChild); } }

  function titleOf(chunk) {
    var md = chunk.metadata || {};
    if (md.title) return String(md.title);
    if (md.breadcrumb) return String(md.breadcrumb).split(" \\u203a ")[0];
    return chunk.document_id;
  }

  function snippetOf(text) {
    text = String(text || "");
    return text.length > 320 ? text.slice(0, 320) + "\\u2026" : text;
  }

  function render(hits) {
    clear(resultsEl);
    if (!hits.length) {
      var none = document.createElement("p");
      none.className = "empty";
      none.textContent = "No results";
      resultsEl.appendChild(none);
      return;
    }
    hits.forEach(function (hit) {
      var chunk = hit.chunk || {};
      var md = chunk.metadata || {};
      var item = document.createElement("div");
      item.className = "result";
      var h = document.createElement("h2");
      h.textContent = titleOf(chunk);
      item.appendChild(h);
      var meta = document.createElement("div");
      meta.className = "meta";
      meta.textContent = chunk.document_id + " \\u00b7 score " + Number(hit.score).toFixed(4);
      item.appendChild(meta);
      var snip = document.createElement("div");
      snip.className = "snippet";
      snip.textContent = snippetOf(chunk.content);
      item.appendChild(snip);
      if (md.url && /^(https?|file):/i.test(String(md.url))) {
        var link = document.createElement("a");
        link.href = String(md.url);
        link.textContent = "open document";
        link.rel = "noopener";
        item.appendChild(document.createElement("div")).appendChild(link);
      }
      resultsEl.appendChild(item);
    });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    var query = document.getElementById("query").value.trim();
    if (!query) return;
    var user = document.getElementById("user").value.trim();
    var groups = document.getElementById("groups").value.trim();
    var headers = { "Content-Type": "application/json" };
    if (user) headers["X-OpenRAG-User"] = user;
    if (groups) headers["X-OpenRAG-Groups"] = groups;
    statusEl.className = "meta";
    statusEl.textContent = "Searching\\u2026";
    fetch("/v1/search", {
      method: "POST",
      headers: headers,
      body: JSON.stringify({ query: query, top_k: 10 })
    }).then(function (response) {
      if (!response.ok) {
        return response.text().then(function (text) {
          throw new Error("Search failed (" + response.status + ")" + (text ? ": " + text : ""));
        });
      }
      return response.json();
    }).then(function (hits) {
      statusEl.textContent = hits.length + (hits.length === 1 ? " result" : " results");
      render(hits);
    }).catch(function (err) {
      statusEl.className = "meta error";
      statusEl.textContent = "Error: " + (err && err.message ? err.message : String(err));
      clear(resultsEl);
    });
  });
})();
</script>
</body>
</html>
"""
