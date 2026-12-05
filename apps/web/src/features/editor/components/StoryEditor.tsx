import { useEffect } from 'react';
import { EditorContent } from '@tiptap/react';
import { useStoryEditor } from '../hooks/useStoryEditor';
import EditorToolbar from './EditorToolbar';
import '../editor.css';

interface StoryEditorProps {
  content: string;
  onChange?: (markdown: string) => void;
  readOnly?: boolean;
  placeholder?: string;
  legacyId?: string;
}

export default function StoryEditor({
  content,
  onChange,
  readOnly = false,
  placeholder,
  legacyId,
}: StoryEditorProps) {
  const editor = useStoryEditor({
    content,
    editable: !readOnly,
    placeholder,
    onUpdate: onChange,
  });

  // Sync content from outside (e.g. loading existing story)
  useEffect(() => {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    if (editor && content !== (editor.storage as any).markdown.getMarkdown()) {
      // Not a member edit, so it is not reported through onChange: that would
      // create or save a story (and record a question's answer) before anything
      // was typed. A seeded quote differs from the editor's normalised markdown.
      editor.commands.setContent(content, { emitUpdate: false });
    }
  }, [content, editor]);

  if (!editor) return null;

  if (readOnly) {
    return (
      <div className="story-editor story-editor--reading font-serif text-[17px] leading-relaxed">
        <EditorContent editor={editor} />
      </div>
    );
  }

  return (
    <div className="story-editor rounded-lg border border-neutral-200 bg-white overflow-hidden focus-within:border-theme-primary focus-within:ring-2 focus-within:ring-theme-primary/20 transition-colors">
      <EditorToolbar editor={editor} legacyId={legacyId} />
      <div className="px-6 py-4">
        <EditorContent editor={editor} />
      </div>
    </div>
  );
}
