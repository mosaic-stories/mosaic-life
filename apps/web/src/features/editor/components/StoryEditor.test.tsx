import { describe, it, expect } from 'vitest';
import { render, waitFor, within } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import StoryEditor from './StoryEditor';

function renderEditor(content: string, readOnly = false) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <StoryEditor content={content} readOnly={readOnly} />
    </QueryClientProvider>,
  );
}

describe('StoryEditor', () => {
  it('renders unescaped markdown links and images as live elements', async () => {
    const { container } = renderEditor(
      'Visit [live link](https://x.example) and ![live image](https://x.example/p.png)',
    );
    await waitFor(() => {
      const body = container.querySelector('.ProseMirror');
      expect(body).not.toBeNull();
      expect(body?.querySelectorAll('a')).toHaveLength(1);
      expect(body?.querySelectorAll('img')).toHaveLength(1);
    });
  });

  it('renders escaped link and image syntax from a captured draft as plain text', async () => {
    const tidiedDraft = [
      String.raw`Read [our letter]\(https://x.example), [note][ref], !\[portrait]\(https://x.example/p.png) and \<https://x.example>.`,
      String.raw`[ref]\: https://x.example/ref`,
    ].join('\n\n');

    for (const readOnly of [false, true]) {
      const { container, unmount } = renderEditor(tidiedDraft, readOnly);
      const body = await waitFor(() => {
        const el = container.querySelector<HTMLElement>('.ProseMirror');
        expect(el).not.toBeNull();
        expect(el).toHaveTextContent(
          'Read [our letter](https://x.example), [note][ref], ![portrait](https://x.example/p.png) and <https://x.example>.',
        );
        return el!;
      });

      expect(body).toHaveTextContent('[ref]: https://x.example/ref');
      expect(body.querySelectorAll('a')).toHaveLength(0);
      expect(body.querySelectorAll('img')).toHaveLength(0);
      expect(within(body).queryByRole('link')).toBeNull();
      expect(within(body).queryByRole('img')).toBeNull();
      unmount();
    }
  });
});
