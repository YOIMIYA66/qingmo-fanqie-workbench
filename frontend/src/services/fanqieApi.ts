import api from './api';

export interface WorkbenchConfig {
  topic: string; reader_api_base: string; book_id: string; book_name: string;
  chapter_count: number; target_words: number; interval_seconds: number;
}
export interface Source {
  id: string; title: string; url: string; text: string; kind: string;
  selected: boolean; reason: string; retrieved_at: string;
}
export interface PlanChapter { number: number; title: string; synopsis: string }
export interface Plan { premise: string; ending: string; chapters: PlanChapter[] }
export interface QueueItem {
  id: string; chapter_id: string | null; chapter_number: number; title: string; status: string;
  attempts: number; remote_id: string; remote_status: string; error: string; words: number;
}
export interface ReleaseEntry {
  number: number; title: string; kind: string; state: string; remote_id: string;
  scheduled_at?: string; remote_status?: string; error?: string;
  schedule_verified?: boolean; body_verified?: boolean;
  volume_id?: string; volume_name?: string; volume_verified?: boolean;
}
export interface Workbench {
  revision: number; run_status: string; mode: 'generate' | 'submit' | 'release'; error: string; connected: boolean;
  state: {
    config: WorkbenchConfig; sources: Source[]; outline: Plan | null; confirmed_hash: string;
    messages: { role: string; content: string }[]; research_warnings: string[];
    comments: { id: string; text: string; likes: number; item_id: string | null }[]; suggestions: string; guidance?: string;
    release?: { chapters: ReleaseEntry[]; book_id: string; book_name: string; replace_count: number; prepared_only: boolean; volumes?: { name: string; first: number; last: number; volume_id: string }[] };
  };
  queue: QueueItem[];
}
export interface Book { book_id: string; book_name: string }
export const fanqieApi = {
  create: (title: string) => api.post<unknown, { project_id: string }>('/fanqie/projects', { title }),
  get: (id: string) => api.get<unknown, Workbench>(`/fanqie/projects/${id}`),
  post: <T = unknown>(id: string, action: string, body: unknown = {}) =>
    api.post<unknown, T>(`/fanqie/projects/${id}/${action}`, body, { timeout: 300000 }),
  put: (id: string, action: string, body: unknown) => api.put(`/fanqie/projects/${id}/${action}`, body),
  login: () => api.post('/fanqie/connection/login'),
  finish: () => api.post<unknown, { books: Book[] }>('/fanqie/connection/finish'),
  books: () => api.get<unknown, { books: Book[] }>('/fanqie/connection/books'),
  preview: (id: string, item: string) => api.get<unknown, { title: string; content: string; summary: string }>(`/fanqie/projects/${id}/queue/${item}`),
};
