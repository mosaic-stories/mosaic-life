import { Loader2, ArrowRight, Plus } from 'lucide-react';
import { Link } from 'react-router-dom';
import Footer from '@/components/Footer';
import { Card } from '@/components/ui/card';
import { useLegacies } from '@/features/legacy/hooks/useLegacies';
import ContextualGreeting from '@/components/dashboard/ContextualGreeting';
import LegacyCard from '@/components/legacy/LegacyCard';
import { QuestionCard } from '@/features/questions';
import { chooseQuestionLegacy } from '@/features/questions/chooseLegacy';
import WaitingCard from '@/features/knowledge/components/WaitingCard';
import RecentStoriesList from '@/components/dashboard/RecentStoriesList';
import QuickActions from '@/components/dashboard/QuickActions';
import SidebarActivity from '@/components/dashboard/SidebarActivity';
import SidebarFavorites from '@/components/dashboard/SidebarFavorites';

export default function DashboardPage() {
  const { data: myLegaciesData, isLoading: myLegaciesLoading } = useLegacies('all', { enabled: true });
  const myLegacies = myLegaciesData?.items;
  // Chosen from the list already loaded; no legacy where the member can
  // contribute means no card and no request.
  const questionLegacy = chooseQuestionLegacy(myLegacies);

  return (
    <div className="min-h-screen flex flex-col">
      {/* Hero */}
      <ContextualGreeting />

      {/* Main Content */}
      <div className="max-w-7xl mx-auto px-6 pb-16 w-full">
        <div className="grid lg:grid-cols-[minmax(0,1fr)_340px] gap-8 mt-8">

          {/* LEFT COLUMN */}
          <div className="min-w-0 space-y-8">
            {questionLegacy && (
              <QuestionCard key={questionLegacy.id} legacyId={questionLegacy.id} legacyName={questionLegacy.name} />
            )}
            <WaitingCard legacies={myLegacies} />

            {/* My Legacies */}
            <section>
              <div className="flex items-center justify-between mb-4">
                <h2
                  id="dashboard-my-legacies-heading"
                  tabIndex={-1}
                  className="text-lg font-serif font-medium tracking-tight focus:outline-none"
                >
                  My Legacies
                </h2>
                <Link
                  to="/my/legacies"
                  className="text-xs text-theme-primary font-medium hover:underline"
                >
                  View all
                </Link>
              </div>

              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                {myLegaciesLoading && (
                  <div className="col-span-full flex items-center justify-center py-12">
                    <Loader2 className="size-6 animate-spin text-theme-primary" />
                  </div>
                )}

                {!myLegaciesLoading && myLegacies?.slice(0, 2).map((legacy) => (
                  <LegacyCard key={legacy.id} legacy={legacy} hideContextBadge />
                ))}

                {!myLegaciesLoading && (!myLegacies || myLegacies.length === 0) && (
                  <Link to="/legacy/new" aria-label="Create a Legacy">
                    <Card className="group flex aspect-[4/3] items-center justify-center border-2 border-dashed border-neutral-300 bg-neutral-50 transition-colors hover:border-theme-primary hover:bg-white hover:shadow-lg">
                      <div className="text-center">
                        <div className="mx-auto mb-3 flex size-14 items-center justify-center rounded-full bg-white text-theme-primary shadow-sm transition-transform group-hover:scale-105">
                          <Plus className="size-7" />
                        </div>
                        <div className="text-sm font-medium text-neutral-800">Create a Legacy</div>
                        <div className="mt-1 text-xs text-neutral-500">Start a new memory space</div>
                      </div>
                    </Card>
                  </Link>
                )}
              </div>

              {!myLegaciesLoading && myLegacies && myLegacies.length > 2 && (
                <div className="mt-4 text-center">
                  <Link
                    to="/my/legacies"
                    className="text-sm text-theme-primary hover:text-theme-primary-dark font-medium inline-flex items-center gap-1"
                  >
                    View all {myLegacies.length} legacies
                    <ArrowRight className="size-4" />
                  </Link>
                </div>
              )}
            </section>

            <RecentStoriesList />
          </div>

          {/* RIGHT SIDEBAR */}
          <div className="min-w-0 space-y-5 lg:sticky lg:top-20 lg:self-start">
            <QuickActions />

            <SidebarActivity />
            <SidebarFavorites />
          </div>

        </div>
      </div>

      <Footer />
    </div>
  );
}
