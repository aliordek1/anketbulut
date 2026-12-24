const $ = (id) => document.getElementById(id);
const make = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children); // metin olarak eklenir, HTML olarak yorumlanmaz (XSS koruması)
  return node;
};
function show(message) { $("error").textContent = message; $("error").hidden = !message; }

async function call(path, method = "GET", body, key) {
  const response = await fetch(path, { method, body: body && JSON.stringify(body),
    headers: { "Content-Type": "application/json", ...(key && { "X-Manager-Key": key }) } });
  if (response.status === 204) return null;
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Soruyu ve en az iki farklı seçeneği kontrol edin.");
  return data;
}

function render(survey) {
  const total = survey.options.reduce((sum, o) => sum + o.votes, 0);
  const card = make("article", { className: "card survey" }, make("h2", {}, survey.question));
  for (const option of survey.options) {
    const button = make("button", { className: "quiet" }, "Oy ver");
    button.addEventListener("click", () => call(`/api/surveys/${survey.id}/vote`, "POST", { option_id: option.id }).then(load, (e) => show(e.message)));
    const fill = make("i");
    fill.style.width = `${total ? (100 * option.votes) / total : 0}%`;
    card.append(make("div", { className: "option" }, make("span", {}, option.label),
      make("span", { className: "soft" }, `${option.votes} oy`), button, make("div", { className: "bar" }, fill)));
  }
  return card;
}

async function load() {
  const surveys = await call("/api/surveys");
  $("list").replaceChildren(...(surveys.length ? surveys.map(render)
    : [make("p", { className: "soft" }, "Henüz anket yok. İlk anketi yandaki formdan yayınla.")]));
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  show("");
  try {
    const options = $("options").value.split("\n").map((s) => s.trim()).filter(Boolean);
    await call("/api/surveys", "POST", { question: $("question").value, options }, $("key").value);
    $("question").value = $("options").value = "";
    await load();
  } catch (error) { show(error.message); }
});
call("/api/info").then((info) => { $("tenant").textContent = document.title = info.title; });
load();
