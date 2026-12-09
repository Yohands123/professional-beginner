// Runs on YOUR device before anything is sent. Same patterns as the server.
const PATTERNS = [
  ["AWS access key", /\b(AKIA|ASIA|AGPA|AIDA|AROA|ANPA)[A-Z0-9]{16}\b/g],
  ["AWS secret key", /aws.{0,20}(secret|key).{0,5}[:=]\s*['"]?[A-Za-z0-9/+=]{40}/gi],
  ["Private key", /-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)/g],
  ["GitHub token", /\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b/g],
  ["API key", /\b(sk|rk|pk)-[A-Za-z0-9_\-]{20,}\b/g],
  ["Slack token", /\bxox[abprs]-[A-Za-z0-9\-]{10,}\b/g],
  ["Google API key", /\bAIza[0-9A-Za-z\-_]{35}\b/g],
  ["Password", /\b(password|passwd|pwd)\s*[:=]\s*\S+/gi],
  ["Connection string", /\b[a-z]+:\/\/[^\s:/@]+:[^\s@]+@[^\s]+/gi],
];

export function redact(text) {
  if (typeof text !== "string") return { text, found: [] };
  const found = [];
  for (const [kind, re] of PATTERNS) {
    re.lastIndex = 0;
    if (re.test(text)) {
      found.push(kind);
      re.lastIndex = 0;
      text = text.replace(re, `[${kind.toUpperCase()} REMOVED]`);
    }
  }
  return { text, found };
}
