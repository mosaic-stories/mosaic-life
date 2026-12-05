import SidebarLayout from '@/components/navigation/SidebarLayout';
import { MY_MOSAIC_ITEMS } from '@/lib/navigation';

export default function MyMosaicLayout() {
  return <SidebarLayout items={MY_MOSAIC_ITEMS} />;
}
