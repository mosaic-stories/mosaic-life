import { NavLink } from 'react-router-dom';
import { MY_MOSAIC_ITEMS } from '@/lib/navigation';
import { cn } from '@/components/ui/utils';

export default function BottomTabBar() {
  return (
    <nav
      aria-label="My Mosaic"
      className="fixed bottom-0 left-0 right-0 z-50 bg-white border-t border-neutral-200 md:hidden pb-[env(safe-area-inset-bottom)]"
    >
      <div className="grid grid-cols-5 px-2 py-2">
        {MY_MOSAIC_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.path}
              to={item.path}
              className={({ isActive }) =>
                cn(
                  'flex min-w-0 flex-col items-center gap-0.5 px-0.5 py-1 text-[10px] transition-colors',
                  isActive
                    ? 'text-theme-primary'
                    : 'text-neutral-500 hover:text-neutral-700',
                )
              }
            >
              <Icon className="size-5" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </div>
    </nav>
  );
}
