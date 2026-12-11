import React, { useState, useEffect, useRef } from 'react';
import { Activity, BookOpen, CircleHelp, FolderOpen, GraduationCap, LayoutDashboard, MessageSquare, Send, SlidersHorizontal } from 'lucide-react';
import { LoginPage } from './pages/LoginPage';
import { WelcomePage } from './pages/WelcomePage';
import { ConfigPage } from './pages/ConfigPage';
import { SubmitJobPage } from './pages/SubmitJobPage';
import { MonitorPage } from './pages/MonitorPage';
import { AssistantPage } from './pages/AssistantPage';
import { FilesPage } from './pages/FilesPage';
import { CoursesPage } from './pages/CoursesPage';
import { useCurriculumAgent } from './hooks/useCurriculumAgent';
import { useScreenAssistant } from './hooks/useScreenAssistant';
import { TERMINAL } from './components/assistant/session';
import { AssistantDrawer } from './components/assistant/AssistantDrawer';
import { UserTokenDropdown } from './components/UserTokenDropdown';
import { ThemeToggle } from './components/ThemeToggle';
import { Tour } from './components/tour/Tour';
import { MAIN_TOUR, PAGE_TOURS, type TourStep } from './components/tour/steps';
import { markTourDone, TOUR_EVENT, tourDone } from './utils/tour';
import { getStoredToken } from './utils/storage';
import { parseJwt } from './utils/jwt';

type Tab = 'welcome' | 'config' | 'submit' | 'monitor' | 'courses' | 'assistant' | 'files';

const NAV: Array<{ tab: Tab; label: string; Icon: typeof Activity }> = [
  { tab: 'welcome', label: 'Overview', Icon: LayoutDashboard },
  { tab: 'assistant', label: 'Assistant', Icon: MessageSquare },
  { tab: 'config', label: 'Curriculum Config', Icon: SlidersHorizontal },
  { tab: 'submit', label: 'Submit Job', Icon: Send },
  { tab: 'monitor', label: 'Live Monitor', Icon: Activity },
  { tab: 'courses', label: 'Courses', Icon: BookOpen },
  { tab: 'files', label: 'Files', Icon: FolderOpen },
];

const App: React.FC = () => {
  const [activeToken, setActiveToken] = useState<string | null>(getStoredToken());
  const [activeTab, setActiveTab] = useState<Tab>('welcome');
  const [selectedPresetKey, setSelectedPresetKey] = useState<string | undefined>(undefined);
  const [submittedJobId, setSubmittedJobId] = useState<string | null>(null);
  const [filesJobUuid, setFilesJobUuid] = useState<string | null>(null);
  const openFiles = (jobUuid: string) => {
    setFilesJobUuid(jobUuid);
    setActiveTab('files');
  };
  // Lives here, not in AssistantPage, so model turns and job polling keep running while another tab is open
  const agent = useCurriculumAgent();
  const screenHelper = useScreenAssistant(); // the drawer's own, more limited assistant
  const runningTasks = agent.state.runs.filter((r) => !TERMINAL.includes(r.lastStatus ?? '')).length;

  // Tours: the main one on this browser's first sign-in, then each page's own on its first visit
  const [tour, setTour] = useState<{ key: string; steps: TourStep[]; page: boolean; run: number } | null>(null);
  const holdTab = useRef<Tab | null>(null); // the page the main tour ended on waits for its next visit, so tours don't stack
  const startTour = (key: string) =>
    setTour({ key, steps: key === 'main' ? MAIN_TOUR : PAGE_TOURS[key] ?? [], page: key !== 'main', run: Date.now() });
  const closeTour = () => {
    if (!tour) return;
    markTourDone(tour.key);
    if (tour.key === 'main') holdTab.current = activeTab;
    setTour(null);
  };
  useEffect(() => {
    if (!activeToken || tour) return;
    if (!tourDone('main')) return startTour('main');
    if (holdTab.current === activeTab) return;
    holdTab.current = null;
    if (!tourDone(activeTab)) startTour(activeTab);
  }, [activeToken, activeTab, tour]);
  useEffect(() => {
    const onRequest = () => startTour(activeTab); // PageHeader's "Tour this page"
    window.addEventListener(TOUR_EVENT, onRequest);
    return () => window.removeEventListener(TOUR_EVENT, onRequest);
  }, [activeTab]);

  useEffect(() => {
    const checkAuth = () => {
      const token = getStoredToken();
      if (!token) {
        setActiveToken(null);
        return;
      }
      const parsed = parseJwt(token);
      if (!parsed || parsed.isExpired) {
        setActiveToken(null);
      } else {
        setActiveToken(token);
      }
    };

    checkAuth();
    const interval = setInterval(checkAuth, 30000);
    return () => clearInterval(interval);
  }, []);

  if (!activeToken) {
    return <LoginPage onLoginSuccess={(tok) => setActiveToken(tok)} />;
  }

  return (
    <div className="app-layout app-layout-sidebar">
      <aside className="app-sidebar">
        <button type="button" className="brand-btn" onClick={() => setActiveTab('welcome')}>
          <span className="brand-mark" aria-hidden="true">
            <GraduationCap size={16} />
          </span>
          <span>Smart Curriculum Designer</span>
        </button>

        <nav className="side-nav" aria-label="Primary Navigation" data-tour="nav">
          {NAV.map(({ tab, label, Icon }) => (
            <button
              key={tab}
              type="button"
              className={`side-nav-item ${activeTab === tab ? 'active' : ''}`}
              aria-current={activeTab === tab ? 'page' : undefined}
              data-tour={`nav-${tab}`}
              onClick={() => setActiveTab(tab)}
            >
              <Icon size={16} aria-hidden="true" />
              <span>{label}</span>
              {tab === 'assistant' && runningTasks > 0 && (
                <span className="nav-badge" aria-label={`${runningTasks} background task${runningTasks > 1 ? 's' : ''} running`}>
                  {runningTasks}
                </span>
              )}
            </button>
          ))}
        </nav>

        <div className="app-sidebar-foot">
          <UserTokenDropdown onLogout={() => setActiveToken(null)} />
          <div className="sidebar-foot-tools">
            <ThemeToggle />
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => startTour('main')}>
              <CircleHelp size={14} aria-hidden="true" />
              <span>Replay tour</span>
            </button>
          </div>
        </div>
      </aside>

      <main className="main-content">
        {activeTab === 'welcome' && (
          <WelcomePage
            onNavigate={(tab, preset) => {
              if (preset) {
                setSelectedPresetKey(preset);
              }
              setActiveTab(tab);
            }}
            onOpenJob={(jobUuid) => {
              setSubmittedJobId(jobUuid);
              setActiveTab('monitor');
            }}
          />
        )}
        {activeTab === 'config' && (
          <ConfigPage
            initialPresetKey={selectedPresetKey}
            onNavigateToSubmit={() => setActiveTab('submit')}
          />
        )}
        {activeTab === 'submit' && (
          <SubmitJobPage
            onJobSubmitted={(jobUuid: string) => {
              setSubmittedJobId(jobUuid);
              setActiveTab('monitor');
            }}
          />
        )}
        {activeTab === 'assistant' && <AssistantPage agent={agent} onOpenFiles={openFiles} />}
        {activeTab === 'monitor' && (
          <MonitorPage initialJobId={submittedJobId || undefined} onOpenFiles={openFiles} />
        )}
        {activeTab === 'courses' && <CoursesPage onOpenFiles={openFiles} />}
        {activeTab === 'files' && <FilesPage initialJobUuid={filesJobUuid || undefined} />}
      </main>
      {activeTab !== 'assistant' && (
        <AssistantDrawer
          helper={screenHelper}
          pageLabel={NAV.find((n) => n.tab === activeTab)?.label ?? 'this page'}
          onOpenFull={() => setActiveTab('assistant')}
        />
      )}
      {tour && (
        <Tour
          key={tour.run}
          steps={tour.steps}
          skipMissing={tour.page}
          activeTab={activeTab}
          setTab={(t) => setActiveTab(t as Tab)}
          onClose={closeTour}
        />
      )}
    </div>
  );
};

export default App;
