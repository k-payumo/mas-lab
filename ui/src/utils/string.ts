export const toTitleCase = (text: string) => {
  return text
    .replace(/[-_]+/g, " ")
    .split(" ")
    .map((s) => (s ? s[0].toUpperCase() + s.slice(1) : s))
    .join(" ");
};
