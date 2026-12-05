// The portal as a phone app: install it on the home screen, and get notifications even when it is closed.
import { api } from "./api.js";

const OFF_KEY = "sd-push-off";        // the person turned notifications off on this device: don't turn them back on
const HIDE_KEY = "sd-app-tip-hidden"; // the "Get the app / Turn on notifications" tip was dismissed (until a date)

let installEvent = null;
const listeners = new Set();
const changed = () => listeners.forEach((fn) => { try { fn(); } catch { /* ignore */ } });
export const onPwaChange = (fn) => { listeners.add(fn); return () => listeners.delete(fn); };

export const isStandalone = () => window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
export const isIOS = () => /iphone|ipad|ipod/i.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
export const isAndroid = () => /android/i.test(navigator.userAgent);
export const isPhone = () => isIOS() || isAndroid();
export const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;
/** iPhone/iPad only allow notifications once the app is on the home screen. */
export const pushPossibleHere = () => pushSupported() && !(isIOS() && !isStandalone());
export const canInstallNow = () => !!installEvent;

window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installEvent = e; changed(); });
window.addEventListener("appinstalled", () => { installEvent = null; changed(); });

export async function promptInstall() {
  if (!installEvent) return "unavailable";
  installEvent.prompt();
  const { outcome } = await installEvent.userChoice;
  installEvent = null; changed();
  return outcome;   // "accepted" | "dismissed"
}

/** Register the service worker; tapping a notification while the app is open goes straight to the ticket. */
export async function registerServiceWorker(onPush) {
  if (!("serviceWorker" in navigator)) return;
  try { await navigator.serviceWorker.register("/sw.js", { scope: "/" }); } catch { return; }
  navigator.serviceWorker.addEventListener("message", (e) => {
    const m = e.data || {};
    if (m.type === "open" && m.url) {
      const u = new URL(m.url, location.origin);
      if (u.hash && u.hash !== location.hash) location.hash = u.hash;
    }
    if (m.type === "push") onPush?.(m.data);
  });
}

async function subscription() {
  if (!pushSupported()) return null;
  const reg = await navigator.serviceWorker.getRegistration("/");
  return reg ? reg.pushManager.getSubscription() : null;
}

function keyBytes(b64) {
  const s = (b64 + "=".repeat((4 - (b64.length % 4)) % 4)).replace(/-/g, "+").replace(/_/g, "/");
  return Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
}
const sameKey = (sub, key) => {
  const a = sub.options && sub.options.applicationServerKey;
  if (!a) return true;
  const x = new Uint8Array(a), y = keyBytes(key);
  return x.length === y.length && x.every((v, i) => v === y[i]);
};

/** "on" | "off" | "blocked" | "install-first" (iPhone) | "unsupported" */
export async function pushState() {
  if (!pushSupported()) return isIOS() && !isStandalone() ? "install-first" : "unsupported";
  if (isIOS() && !isStandalone()) return "install-first";
  if (Notification.permission === "denied") return "blocked";
  if (Notification.permission !== "granted") return "off";
  return (await subscription()) ? "on" : "off";
}

/** Ask permission (must follow a tap) and register this device for the signed-in person. */
export async function enablePush() {
  if (!pushPossibleHere()) throw new Error(isIOS() ? "Add the app to your Home Screen first, then open it from there." : "This browser can't show notifications.");
  const perm = Notification.permission === "granted" ? "granted" : await Notification.requestPermission();
  if (perm !== "granted") {
    throw new Error(perm === "denied" ? "Notifications are blocked for this site. Allow them in your phone or browser settings, then try again."
      : "Notifications were not allowed.");
  }
  const reg = await navigator.serviceWorker.ready;
  const { public_key: key } = await api.get("/push/key");
  let sub = await reg.pushManager.getSubscription();
  if (sub && !sameKey(sub, key)) { await sub.unsubscribe(); sub = null; }
  if (!sub) {
    const slow = new Promise((_, no) => setTimeout(() => no(new Error(
      "Couldn't reach the notification service. Check the internet connection and try again.")), 20000));
    sub = await Promise.race([reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) }), slow]);
  }
  const j = sub.toJSON();
  await api.post("/push/subscribe", { endpoint: j.endpoint, keys: j.keys });
  try { localStorage.removeItem(OFF_KEY); } catch { /* storage blocked */ }
  changed();
}

export async function disablePush() {
  const sub = await subscription();
  if (sub) {
    try { await api.post("/push/unsubscribe", { endpoint: sub.endpoint }); } catch { /* signed out already */ }
    try { await sub.unsubscribe(); } catch { /* ignore */ }
  }
  try { localStorage.setItem(OFF_KEY, "1"); } catch { /* storage blocked */ }
  changed();
}

/** After sign-in: if this device already allowed notifications, link it to whoever signed in (no prompt). */
export async function resumePush() {
  try {
    if (!pushPossibleHere() || Notification.permission !== "granted" || localStorage.getItem(OFF_KEY)) return;
    await enablePush();
  } catch { /* stays off until they turn it on */ }
}

/** The device to stop notifying when the person signs out here (sent with the sign-out request). */
export async function endpointForSignOut() {
  try { return (await subscription())?.endpoint || null; } catch { return null; }
}

export function tipHidden() {
  try { return Number(localStorage.getItem(HIDE_KEY) || 0) > Date.now(); } catch { return false; }
}
export function hideTip(days = 14) {
  try { localStorage.setItem(HIDE_KEY, String(Date.now() + days * 86400000)); } catch { /* storage blocked */ }
}
