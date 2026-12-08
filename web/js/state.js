// Shared mutable state for the page.
export const S = {
  me: null, how: null, user: null, cluster: null, strict: false,
  data: null,            // /api/user/<u>
  selId: null, detail: null,
  fs: null, hist: null, parts: null,
  traffic: null, trafficPart: null, hours: 0, playing: null,
  anon: localStorage.getItem("anon") !== "0",
  whatif: { values: null, result: null, baseline: null, busy: false },
  expanded: new Set(), filter: "all", showAll: false, partFilter: "mine",
};
export const label = (u) => (S.anon && u !== S.user && u ? u.slice(0, 1) + "•••" : u);
