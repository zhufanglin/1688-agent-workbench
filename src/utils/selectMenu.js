export function nextMenuIndex(currentIndex, key, itemCount) {
  if (itemCount <= 0) return -1;
  if (key === 'ArrowDown') return (currentIndex + 1 + itemCount) % itemCount;
  if (key === 'ArrowUp') return (currentIndex - 1 + itemCount) % itemCount;
  if (key === 'Home') return 0;
  if (key === 'End') return itemCount - 1;
  return Math.max(0, Math.min(currentIndex, itemCount - 1));
}
