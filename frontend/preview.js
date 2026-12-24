"use strict";

// Only the loopback server and file-based demo use this local data source.
function previewDirectory(people, snapshotDate) {
  const schools = [...new Set(people.map(a => a.school))].sort();
  const fields = [...new Set(people.flatMap(a => a.languages))].filter(v => v !== "全部方向");
  const releaseId = snapshotDate || "demo";
  const catalog = {
    releaseId, snapshotDate: snapshotDate || "本地示例", matchingEnabled: false,
    items: [{ id: "cs", name: "计算机", fields, schools: Object.fromEntries(schools.map(s => [s, s])),
      hasSchoolRank: false, hasAdmissionFilter: false, presets: { balanced: [55, 15, 10, 10, 10] } }]
  };
  function browse({ q = "", field, school, period, sort, order, id = [], page = 1 }) {
    const terms = q.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = people.filter(a => {
      if (id.length && !id.includes("cs__" + a.id)) return false;
      if (school && school !== a.school || field && !a.languages.includes(field)) return false;
      const text = [a.name, a.school, a.directions, a.paper, ...a.tags].join(" ").toLowerCase();
      return terms.every(term => text.includes(term));
    }).map(a => {
      const { tags, languages, recent, recentPublications, ...advisor } = a;
      if (period === "recent") advisor.publications = recent?.publications ?? recentPublications;
      return { appointmentId: "cs__" + a.id, advisor };
    });
    const key = ["publications", "citations"].includes(sort) ? sort : "name";
    rows.sort((a, b) => {
      const x = a.advisor[key], y = b.advisor[key];
      if (x == null || y == null) return Number(x == null) - Number(y == null);
      return (order === "desc" ? -1 : 1) * (key === "name" ? x.localeCompare(y) : x - y);
    });
    return { items: rows.slice((page - 1) * 30, page * 30), total: rows.length, page, pageSize: 30, releaseId };
  }
  return { catalog, browse, usage: { aiEnabled: false, preview: true } };
}

if (typeof module !== "undefined") {
  module.exports = previewDirectory;
} else {
  const preview = previewDirectory(catalog);
  window.jiaoliuApi = {
    catalog: async () => preview.catalog,
    usage: async () => preview.usage,
    browse: async params => preview.browse(params),
    releaseDraft: async ({ appointmentId, experience }) => {
      const advisorId = appointmentId.slice(4);
      const person = catalog.find(a => a.id === advisorId);
      return { subject: "Research enquiry — " + person.outreach,
        body: `Dear Professor ${person.name.split(" ").at(-1)},\n\nI am interested in your work on ${person.outreach}. ${experience}\n\nAre you accepting PhD students?\n\nBest regards,\n[Your name]` };
    }
  };
}
