import { uploadFile } from './uploadAdapter';

export function readLocalFile(file, onProgress) {
  return uploadFile(file, { onProgress });
}
