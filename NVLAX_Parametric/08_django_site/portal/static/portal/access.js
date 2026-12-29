(function () {
  const $ = (id) => document.getElementById(id);
  const csrf = () => (document.cookie.match(/(?:^|; )csrftoken=([^;]+)/) || [])[1] || "";

  function esc(s) {
    const d = document.createElement("div");
    d.textContent = s == null ? "" : String(s);
    return d.innerHTML;
  }

  async function call(url, body) {
    const opt = body === undefined ? {} : {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf() },
      body: JSON.stringify(body),
    };
    const r = await fetch(url, opt);
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.status);
    return j;
  }

  function table(rows, cols) {
    if (!rows.length) return '<span class="muted">none</span>';
    return "<table><tr>" + cols.map((c) => "<th>" + esc(c.h) + "</th>").join("") + "</tr>" +
      rows.map((r) => "<tr>" + cols.map((c) => "<td>" + c.f(r) + "</td>").join("") + "</tr>").join("") +
      "</table>";
  }

  async function load() {
    const j = await call("/api/access/");
    const pend = j.requests.filter((r) => r.status === "pending");
    $("requests").innerHTML = table(pend, [
      { h: "IDSID", f: (r) => esc(r.idsid) },
      { h: "Email", f: (r) => esc(r.email) },
      { h: "Message", f: (r) => esc(r.message) },
      { h: "Updated", f: (r) => esc(r.updated.slice(0, 16).replace("T", " ")) },
      { h: "", f: (r) => '<button data-id="' + r.id + '" data-d="approve">Approve</button> ' +
                        '<button data-id="' + r.id + '" data-d="deny">Deny</button>' },
    ]);
    $("allowed").innerHTML = table(j.allowed, [
      { h: "Email", f: (a) => esc(a.email) },
      { h: "Type", f: (a) => a.kind === "group" ? "list / group (members checked at sign-in)" : "person" },
      { h: "IDSID", f: (a) => a.kind === "group" ? "" : (esc(a.idsid) || '<span class="muted">binds at first sign-in</span>') },
      { h: "Added by", f: (a) => esc(a.added_by) },
      { h: "", f: (a) => '<button data-rm="' + a.id + '">Remove</button>' },
    ]);
  }

  document.addEventListener("click", async (e) => {
    const t = e.target;
    try {
      if (t.dataset.d) {
        await call("/api/access/decide/", { id: Number(t.dataset.id), decision: t.dataset.d });
        await load();
      } else if (t.dataset.rm) {
        await call("/api/access/remove/", { id: Number(t.dataset.rm) });
        await load();
      }
    } catch (err) { alert(err.message); }
  });

  $("add-person").addEventListener("click", async () => {
    const name = $("person-name").value.trim();
    const email = $("person-email").value.trim();
    const kind = $("person-kind").value;
    if (!name || !email) {
      $("addmsg").textContent = "Enter the approved person's name and email.";
      return;
    }
    const impact = kind === "group"
      ? "This will grant viewer access to members of the directory group. Continue only if this group is approved."
      : "This will grant viewer access to this directory-verified person.";
    if (!window.confirm(`Confirm approved access for ${name} <${email}>?\n\n${impact}`)) return;
    try {
      const r = await call("/api/access/add/", {
        entries: email,
        expected_kind: kind,
        confirm_group: kind === "group",
      });
      const status = r.added.length ? "Viewer access added." : "This email is already listed.";
      $("addmsg").textContent = `${status} Name is not stored.`;
      $("person-name").value = "";
      $("person-email").value = "";
      await load();
    } catch (err) {
      $("addmsg").textContent = `${err.message}. No access was granted.`;
    }
  });

  load().catch((err) => alert(err.message));
})();
