
/** Settings → "about" section. State lives in SettingsPanel (see SettingsContext). */
export default function AboutSection() {
  return (
    <section className="settings-section about-section">
      <img src="/icon-192.png" alt="Zenith" className="about-logo" />
      <h3 className="settings-section-title">Zenith</h3>
      <p className="settings-section-desc">
        Your own AI workspace: chat, agent tools, email, calendar, notes and research. Use an API
        key or local models. Your data is stored on this machine, with no Zenith account.
      </p>
      <p className="setting-hint">Version {typeof __APP_VERSION__ !== "undefined" ? __APP_VERSION__ : "dev"}</p>
    </section>
  );
}
