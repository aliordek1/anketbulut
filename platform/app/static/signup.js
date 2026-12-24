const $ = (id) => document.getElementById(id);
let slugEdited = false;

function slugify(text) {
  const map = { ç: "c", ğ: "g", ı: "i", ö: "o", ş: "s", ü: "u" };
  return text.toLocaleLowerCase("tr").replace(/[çğıöşü]/g, (c) => map[c])
    .replace(/[^a-z0-9]+/g, "-").replace(/^[^a-z]+|-+$/g, "").slice(0, 30).replace(/-+$/, "");
}

$("title").addEventListener("input", () => { if (!slugEdited) $("slug").value = slugify($("title").value); });
$("slug").addEventListener("input", () => { slugEdited = true; });

async function loadConfig() {
  const config = await (await fetch("/api/config")).json();
  $("domain").textContent = "." + config.base_domain;
  config.plans.forEach((plan, i) => {
    const label = document.createElement("label");
    label.className = "plan";
    const radio = Object.assign(document.createElement("input"), { type: "radio", name: "plan", value: plan.id, checked: i === 0 });
    label.append(radio, `${plan.name}: ${plan.replicas} kopya, kopya başına en çok ${plan.memory_mi} MB bellek`);
    $("plans").append(label);
  });
}

async function poll(slug, started) {
  const response = await fetch(`/api/tenants/${slug}`);
  const tenant = await response.json();
  const seconds = Math.round((Date.now() - started) / 1000);
  if (tenant.status === "ready") {
    $("state").textContent = "Ortam hazır";
    $("detail").textContent = `${seconds} saniyede kuruldu.`;
    $("link").href = $("link").textContent = tenant.url;
    $("open").hidden = false;
  } else if (tenant.status === "failed") {
    $("state").textContent = "Ortam kurulamadı";
    $("detail").textContent = tenant.message;
  } else {
    $("detail").textContent = `${tenant.message || "Sıraya alındı"} (${seconds} sn)`;
    setTimeout(() => poll(slug, started), 1000);
  }
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("error").hidden = true;
  $("submit").disabled = true;
  try {
    const response = await fetch("/api/tenants", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: $("title").value, slug: $("slug").value,
        plan: document.querySelector("[name=plan]:checked").value }),
    });
    const body = await response.json();
    if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Bilgileri kontrol edin.");
    $("key").textContent = body.manager_key;
    $("form").hidden = true;
    $("result").hidden = false;
    poll(body.slug, Date.now());
  } catch (error) {
    $("error").textContent = error.message;
    $("error").hidden = false;
    $("submit").disabled = false;
  }
});
loadConfig();
