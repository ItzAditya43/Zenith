/** Built-in characters. Each draws a body; the face is shared, so every
 * character shows every mood. Coordinates are on a 100 × 100 canvas. */
export const BODIES = {
  zen: {
    name: "Zen", ink: "#1b1512", eyes: [38, 62, 48],
    body: (
      <>
        <circle cx="50" cy="54" r="34" fill="#fff7f0" stroke="#1b1512" strokeWidth="5" />
        <path d="M8 66h84" stroke="#1b1512" strokeWidth="5" strokeLinecap="round" />
        <circle className="cp-spark" cx="50" cy="18" r="8" fill="#f2804a" stroke="#1b1512" strokeWidth="3" />
      </>
    ),
  },
  fox: {
    name: "Fox", ink: "#3a1c0d", eyes: [36, 64, 54],
    body: (
      <>
        <path className="cp-ear-l" d="M18 14 L42 34 L20 50 Z" fill="#e8743b" /><path className="cp-ear-r" d="M82 14 L58 34 L80 50 Z" fill="#e8743b" />
        <path d="M24 23 L35 33 L25 40 Z M76 23 L65 33 L75 40 Z" fill="#3a1c0d" />
        <path d="M14 46 Q50 20 86 46 Q84 74 50 92 Q16 74 14 46 Z" fill="#f08a4b" />
        <path d="M14 48 Q30 62 50 92 Q16 76 14 48 Z M86 48 Q70 62 50 92 Q84 76 86 48 Z" fill="#fff3e8" />
        <ellipse cx="50" cy="86" rx="5" ry="4" fill="#3a1c0d" />
      </>
    ),
  },
  cat: {
    name: "Cat", ink: "#10141f", eyes: [36, 64, 54],
    body: (
      <>
        <path className="cp-ear-l" d="M20 44 L22 12 L46 32 Z" fill="#6d7a99" /><path className="cp-ear-r" d="M80 44 L78 12 L54 32 Z" fill="#6d7a99" />
        <path d="M26 32 L27 21 L36 30 Z M74 32 L73 21 L64 30 Z" fill="#f6a5b5" />
        <ellipse cx="50" cy="58" rx="37" ry="32" fill="#7f8dae" /><ellipse cx="50" cy="72" rx="18" ry="13" fill="#e9edf7" />
        <path d="M46 67h8l-4 5z" fill="#f6a5b5" />
        <path d="M8 62l18 4M8 74l18-3M92 62l-18 4M92 74l-18-3" stroke="#e9edf7" strokeWidth="2" strokeLinecap="round" />
      </>
    ),
  },
  bot: {
    name: "Bolt", ink: "#eafff8", eyes: [37, 63, 54], screen: true,
    body: (
      <>
        <path d="M50 24V12" stroke="#7f93a8" strokeWidth="4" /><circle className="cp-spark" cx="50" cy="10" r="6" fill="#4fe0c0" />
        <rect x="6" y="46" width="10" height="22" rx="5" fill="#7f93a8" /><rect x="84" y="46" width="10" height="22" rx="5" fill="#7f93a8" />
        <rect x="13" y="24" width="74" height="64" rx="20" fill="#cfd9e4" /><rect x="21" y="33" width="58" height="45" rx="13" fill="#17202b" />
      </>
    ),
  },
  wisp: {
    name: "Wisp", ink: "#241a4a", eyes: [38, 62, 46],
    body: (
      <>
        <path className="cp-tail" d="M16 50 Q16 12 50 12 Q84 12 84 50 V88 Q76 78 67 88 Q58 96 50 87 Q42 96 33 88 Q24 78 16 88 Z" fill="#b9a7ff" />
        <path d="M27 40 Q30 22 48 20" stroke="#e6deff" strokeWidth="5" strokeLinecap="round" fill="none" />
        <circle cx="29" cy="58" r="5" fill="#ff9fc0" opacity=".7" /><circle cx="71" cy="58" r="5" fill="#ff9fc0" opacity=".7" />
      </>
    ),
  },
  owl: {
    name: "Owl", ink: "#22180f", eyes: [35, 65, 46],
    body: (
      <>
        <path d="M18 14 Q30 26 50 24 Q70 26 82 14 Q92 50 82 74 Q70 94 50 94 Q30 94 18 74 Q8 50 18 14 Z" fill="#8c6242" />
        <path d="M32 66 Q50 58 68 66 Q68 90 50 91 Q32 90 32 66 Z" fill="#e4c9a6" />
        <circle cx="35" cy="46" r="17" fill="#fff6e6" /><circle cx="65" cy="46" r="17" fill="#fff6e6" />
        <path d="M45 56h10l-5 9z" fill="#f2a33a" />
        <path className="cp-ear-l" d="M10 50 Q2 66 14 80 Q18 64 14 50 Z" fill="#6f4c32" /><path className="cp-ear-r" d="M90 50 Q98 66 86 80 Q82 64 86 50 Z" fill="#6f4c32" />
      </>
    ),
  },
};
export const CHARACTERS = Object.entries(BODIES).map(([id, b]) => ({ id, name: b.name }));
