const $ = (id) => document.getElementById(id);
let token = "";
const STATUS = { ready: "Hazır", provisioning: "Kuruluyor", deleting: "Siliniyor", failed: "Hata" };
const number = (value, digits, unit) => value == null ? "-" : `${value.toLocaleString("tr-TR", { maximumFractionDigits: digits })} ${unit}`;

function cell(row, content, numeric) {
  const td = document.createElement("td");
  if (numeric) td.className = "num";
  td.append(content);
  row.append(td);
}

async function call(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "X-Admin-Token": token } });
  const body = await response.json();
  if (!response.ok) throw new Error(body.detail);
  return body;
}

async function load() {
  $("error").hidden = true;
  try {
    const report = await call("/api/report");
    $("login").hidden = true;
    $("report").hidden = $("refresh").hidden = false;
    $("summary").textContent = `${report.tenants.length} müşteri, tahmini aylık toplam fatura ${report.total_month_usd.toLocaleString("tr-TR")} USD`;
    $("rows").replaceChildren(...report.tenants.map((t) => {
      const row = document.createElement("tr");
      const link = Object.assign(document.createElement("a"), { href: t.url, textContent: t.title });
      cell(row, link); cell(row, t.plan); cell(row, STATUS[t.status]);
      cell(row, number(t.provision_seconds, 1, "sn"), true);
      cell(row, t.samples ? number(t.cpu_m, 1, "m") : "-", true);
      cell(row, t.samples ? number(t.memory_mi, 0, "MB") : "-", true);
      cell(row, number(t.db_mb, 2, "MB"), true);
      for (const key of ["direct_usd", "shared_usd", "total_usd"]) cell(row, t[key] == null ? "-" : t[key].toLocaleString("tr-TR", { minimumFractionDigits: 2 }), true);
      const button = Object.assign(document.createElement("button"), { className: "danger", textContent: "Sil" });
      button.disabled = ["provisioning", "deleting"].includes(t.status);
      button.addEventListener("click", async () => {
        if (!confirm(`${t.title} ortamı ve tüm verileri kalıcı olarak silinsin mi?`)) return;
        try { await call(`/api/tenants/${t.slug}`, { method: "DELETE" }); await load(); } catch (e) { show(e); }
      });
      cell(row, button);
      return row;
    }));
  } catch (error) { show(error); }
}
function show(error) { $("error").textContent = error.message; $("error").hidden = false; }
$("login").addEventListener("submit", (event) => { event.preventDefault(); token = $("token").value; load(); });
$("refresh").addEventListener("click", load);
