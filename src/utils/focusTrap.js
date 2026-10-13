export function getNextFocusIndex(currentIndex, length, shiftKey) {
  if (length <= 0) return -1;
  if (currentIndex < 0) return shiftKey ? length - 1 : 0;
  if (shiftKey) return currentIndex <= 0 ? length - 1 : currentIndex - 1;
  return currentIndex >= length - 1 ? 0 : currentIndex + 1;
}
