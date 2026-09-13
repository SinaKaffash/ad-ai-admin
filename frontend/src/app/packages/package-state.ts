export function splitPackageAliases(value: string): string[] {
  return value
    .split("،")
    .flatMap((part) => part.split(","))
    .map((part) => part.trim())
    .filter(Boolean);
}

export function reorderPackageMembers(
  memberIds: string[],
  index: number,
  direction: -1 | 1,
): string[] {
  const target = index + direction;
  if (target < 0 || target >= memberIds.length) return memberIds;
  const next = [...memberIds];
  [next[index], next[target]] = [next[target], next[index]];
  return next;
}
