import { Link, useLocation } from 'react-router-dom';
import { Sparkles } from 'lucide-react';
import { MY_MOSAIC_HOME, isMyMosaicPath } from '@/lib/navigation';
import { cn } from '@/components/ui/utils';

export default function MyMosaicLink() {
  const { pathname } = useLocation();
  const isActive = isMyMosaicPath(pathname);

  return (
    <Link
      to={MY_MOSAIC_HOME}
      aria-current={isActive ? 'page' : undefined}
      className={cn(
        'flex items-center gap-2 rounded-md px-3 py-1.5 text-sm font-medium transition-colors',
        isActive ? 'text-theme-primary' : 'text-neutral-600 hover:text-neutral-900',
      )}
    >
      <Sparkles className="size-4" />
      My Mosaic
    </Link>
  );
}
