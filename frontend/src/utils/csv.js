export function quoteCsvCell(value) {
  const text = String(value);
  const startsWithFormula = /^[\t\r\n]|^\s*[=+\-@＝＋－＠]/u.test(text);
  const safeText = typeof value === 'string' && startsWithFormula ? `'${text}` : text;
  return `"${safeText.replace(/"/g, '""')}"`;
}
