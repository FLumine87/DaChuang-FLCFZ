import { saveUserSupplement, type uploadFile } from './mockApi';

export type CollectionMediaKind = 'image' | 'audio';
export type UploadedCollectionMedia = Awaited<ReturnType<typeof uploadFile>>;

export function saveCollectionMedia(kind: CollectionMediaKind, upload: UploadedCollectionMedia) {
  return saveUserSupplement({
    kind,
    filename: upload.filename,
    url: upload.url,
    description: upload.analysis,
    analysisMode: 'retrieval',
    consent: true,
  });
}
