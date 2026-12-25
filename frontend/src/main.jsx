import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
// Self-hosted fonts (no Google Fonts CDN — everything stays local, same
// as the rest of the app). Only the weights the theme system actually uses.
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";
import "@fontsource/inter/700.css";
import "@fontsource/space-grotesk/500.css";
import "@fontsource/space-grotesk/600.css";
import "@fontsource/space-grotesk/700.css";
import "@fontsource/jetbrains-mono/400.css";
import "@fontsource/jetbrains-mono/500.css";
import "@fontsource/jetbrains-mono/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "@fontsource/ibm-plex-mono/600.css";
import "@fontsource/bebas-neue/400.css";
import "@fontsource/geist/400.css";
import "@fontsource/geist/500.css";
import "@fontsource/geist/600.css";
import "@fontsource/geist-mono/400.css";
import "@fontsource/geist-mono/500.css";
import "./styles/global.css";
import "./styles/app.css";
import App from "./App.jsx";
import SharedConversationView from "./components/SharedConversationView.jsx";
import Quickbar from "./components/Quickbar.jsx";
import Companion from "./components/companion/Companion.jsx";

// No router dependency for one route: a share link is just a hash the
// backend never sees (#/share/<token>), so a plain string check is all
// that's needed to swap the whole app out for the read-only view.
const shareMatch = window.location.hash.match(/^#\/share\/(.+)$/);

createRoot(document.getElementById("root")).render(
  <StrictMode>
    {shareMatch ? (
      <SharedConversationView token={shareMatch[1]} />
    ) : window.location.hash === "#/quickbar" ? (
      <Quickbar />
    ) : window.location.hash === "#/companion" ? (
      <Companion />
    ) : (
      <App />
    )}
  </StrictMode>
);

// Register the app-shell service worker only in a production build — in the
// Vite dev server it would cache assets and break hot-module reloading.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js").catch(() => {
      /* SW is a progressive enhancement — ignore registration failures */
    });
  });
}
