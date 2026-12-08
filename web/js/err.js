// Collects uncaught errors so they can be inspected (window.__errs) when debugging.
window.__errs = [];
addEventListener("error", (e) => window.__errs.push(String(e.message) + " @" + (e.filename || "").split("/").pop() + ":" + e.lineno));
addEventListener("unhandledrejection", (e) => window.__errs.push("promise: " + (e.reason && e.reason.message || e.reason)));
