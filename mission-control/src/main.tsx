import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App';
import { get } from './lib/api';
import { followService, startLang } from './lib/taal';
import './styles.css';

// owner 16-12: no browser menu (Terug, Opslaan als, Afdrukken, Vertalen…) on the app itself. It stays where it helps:
// in text fields (plakken), on selected text (kopiëren), on links and images, and in the open preview/screenshots.
document.addEventListener('contextmenu', (e) => {
  const el = e.target instanceof Element ? e.target : null;
  const editable = el?.closest('input, textarea, select, [contenteditable=""], [contenteditable="true"]');
  const selected = (window.getSelection()?.toString() ?? '').trim() !== '';
  const useful = el?.closest('a[href], img, iframe, video, [data-contextmenu]');
  if (!editable && !selected && !useful) e.preventDefault();
});

void startLang().then(() => {
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
  void get<{ taal?: { scherm?: 'nl' | 'en' } }>('/v2/settings').then((s) => followService(s.taal?.scherm)).catch(() => undefined);
});
