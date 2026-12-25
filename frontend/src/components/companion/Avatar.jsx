import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import { BODIES } from "./characters.jsx";

function Eyes({ mood, ink, eyes: [l, r, y] }) {
  const line = { stroke: ink, strokeWidth: 4, strokeLinecap: "round", fill: "none" };
  if (mood === "done") return <path d={`M${l - 6} ${y + 2}q6-8 12 0M${r - 6} ${y + 2}q6-8 12 0`} {...line} />;
  if (mood === "failed") return <path d={`M${l - 5} ${y - 4}l10 8m0-8l-10 8M${r - 5} ${y - 4}l10 8m0-8l-10 8`} {...line} />;
  const size = mood === "waiting" ? 7 : 5.5;
  return (
    <g className="cp-eyes" style={{ transformOrigin: `50px ${y}px` }}>
      <circle cx={l} cy={y} r={size} fill={ink} /><circle cx={r} cy={y} r={size} fill={ink} />
      {ink !== "#eafff8" && <><circle cx={l + 2} cy={y - 2} r="1.8" fill="#fff" /><circle cx={r + 2} cy={y - 2} r="1.8" fill="#fff" /></>}
    </g>
  );
}

/** Your own picture. Loaded with the app's credentials, since an <img> can't
 * send them when a passcode is set. */
function Picture({ mood, version }) {
  const [src, setSrc] = useState(null);
  const state = mood === "failed" ? "idle" : mood;
  useEffect(() => {
    let url = null, alive = true;
    api.companionPicture(state).then((b) => { if (alive) setSrc((url = URL.createObjectURL(b))); }).catch(() => alive && setSrc(null));
    return () => { alive = false; if (url) URL.revokeObjectURL(url); };
  }, [state, version]);
  return src ? <img className="cp-picture" src={src} alt="" draggable={false} /> : null;
}

/** mood: idle | working | waiting | done | failed */
export default function Avatar({ id = "zen", mood = "idle", size = 96, version = 0 }) {
  const c = BODIES[id] || BODIES.zen;
  return (
    <span className={`cp-avatar is-${mood}`} style={{ width: size, height: size }}>
      <span className="cp-move">
        {id === "custom" ? <Picture mood={mood} version={version} /> : (
          <svg viewBox="0 0 100 100" width="100%" height="100%" aria-hidden="true">{c.body}<Eyes mood={mood} ink={c.ink} eyes={c.eyes} /></svg>
        )}
      </span>
      {mood === "working" && <span className="cp-dots" aria-hidden="true"><i /><i /><i /></span>}
      {mood === "waiting" && <span className="cp-badge" aria-hidden="true">!</span>}
    </span>
  );
}
