import React, { useState, useEffect } from 'react';
import { Activity, FolderOpen, GraduationCap, LayoutDashboard, MessageSquare, Send, SlidersHorizontal } from 'lucide-react';
import { LoginPage } from './pages/LoginPage';
import { WelcomePage } from './pages/WelcomePage';
import { ConfigPage } from './pages/ConfigPage';
import { SubmitJobPage } from './pages/SubmitJobPage';
import { MonitorPage } from './pages/MonitorPage';
import { AssistantPage } from './pages/AssistantPage';
import { FilesPage } from './pages/FilesPage';
import { useCurriculumAgent } from './hooks/useCurriculumAgent';
import { useScreenAssistant } from './hooks/useScreenAssistant';
import { TERMINAL } from './components/assistant/session';
import { AssistantDrawer } from './components/assistant/AssistantDrawer';
import { UserTokenDropdown } from './components/UserTokenDropdown';
import { getStoredToken } from './utils/storage';
import { parseJwt } from './utils/jwt';

type Tab = 'welcome' | 'config' | 'submit' | 'monitor' | 'assistant' | 'files';

const NAV: Array<{ tab: Tab; label: string; Icon: typeof Activity }> = [
  { tab: 'welcome', label: 'Overview', Icon: LayoutDashboard },
  { tab: 'assistant', label: 'Assistant', Icon: MessageSquare },
  { tab: 'config', label: 'Curriculum Config', Icon: SlidersHorizontal },
  { tab: 'submit', label: 'Submit Job', Icon: Send },
  { tab: 'monitor', label: 'Live Monitor', Icon: Activity },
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

        <nav className="side-nav" aria-label="Primary Navigation">
          {NAV.map(({ tab, label, Icon }) => (
            <button
              key={tab}
              type="button"
              className={`side-nav-item ${activeTab === tab ? 'active' : ''}`}
              aria-current={activeTab === tab ? 'page' : undefined}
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
        {activeTab === 'files' && <FilesPage initialJobUuid={filesJobUuid || undefined} />}
      </main>
      {activeTab !== 'assistant' && (
        <AssistantDrawer
          helper={screenHelper}
          pageLabel={NAV.find((n) => n.tab === activeTab)?.label ?? 'this page'}
          onOpenFull={() => setActiveTab('assistant')}
        />
      )}
    </div>
  );
};

export default App;
