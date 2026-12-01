// Tour copy. `target` is an element's data-tour attribute; `tab` is the page the step needs; `click` makes the
// educator click the highlighted control to go on.
export interface TourStep { target?: string; tab?: string; title: string; body: string; click?: boolean }

export const MAIN_TOUR: TourStep[] = [
  { tab: 'welcome', title: 'Welcome to Smart Curriculum Designer', body: 'Build a multi-week AI lab course around your own images, run it on the supercomputer, and get lesson plans, notebooks and results back. This quick tour shows you around.' },
  { tab: 'welcome', target: 'nav', title: 'Every page lives here', body: 'Use this sidebar to move between pages. Nothing you do is lost when you switch.' },
  { tab: 'welcome', target: 'nav-assistant', click: true, title: 'Meet the Assistant', body: 'The Assistant can build and launch a whole course with you, just by chatting. Click Assistant.' },
  { tab: 'assistant', target: 'assistant-input', title: 'Describe your class', body: 'Type what you teach and who your students are, in your own words. The Assistant asks about anything it still needs, can split a week into several shorter modules, and runs nothing until you press a button on one of its cards.' },
  { tab: 'assistant', target: 'nav-config', click: true, title: 'Prefer forms?', body: 'You can also set everything up yourself. Click Curriculum Config.' },
  { tab: 'config', target: 'config-sections', title: 'Your course, in parts', body: 'Each tab here is one part of the course: the data, the syllabus, the weekly modules and the lab settings.' },
  { tab: 'config', target: 'page-helper', title: 'Help on every page', body: 'Stuck? This helper sees the page you are on, answers questions about it and can fill in fields for you. It never launches runs.' },
  { tab: 'config', target: 'nav-submit', click: true, title: 'Launch a run', body: 'When a course is ready, you launch it from Submit Job. Click Submit Job.' },
  { tab: 'submit', target: 'job-cluster', title: 'Pick a saved course', body: 'Browse opens the courses you saved from Curriculum Config, newest first. Pick one, then press Submit Run.' },
  { tab: 'submit', target: 'nav-monitor', title: 'Follow your runs', body: 'Runs you launch show up in Live Monitor, with their progress. Once the lessons are written, each run also gets an automatic lesson review.' },
  { tab: 'submit', target: 'nav-courses', click: true, title: 'Your finished courses', body: 'Finished courses and their revisions are collected in one place. Click Courses.' },
  { tab: 'courses', target: 'courses-list', title: 'Courses and reviews', body: 'Each finished course, where it came from, and how its lesson review is going. Pick one to browse and download its slides, notebooks and code.' },
  { target: 'theme-toggle', title: 'Light or dark', body: 'Switch between a light and a dark look any time.' },
  { title: "You're all set", body: 'Each page also has a short tour of its own: look for "Tour this page" at the top. You can replay this tour from the button at the bottom of the sidebar.' },
];

export const PAGE_TOURS: Record<string, TourStep[]> = {
  welcome: [
    { target: 'overview-steps', title: 'The usual flow', body: 'Configure a course, submit it as a run, then track it and download the results. Each card takes you to that step.' },
    { target: 'recent-runs', title: 'Your recent runs', body: 'Your latest runs and their status. Open one to see it in Live Monitor.' },
    { target: 'page-helper', title: 'Ask about any page', body: 'Questions about what you see? Ask here.' },
  ],
  assistant: [
    { target: 'assistant-input', title: 'Chat here', body: 'Describe your course in your own words. Enter sends, Shift+Enter starts a new line. You can keep chatting while it works.' },
    { target: 'assistant-input-log', title: 'Cards, not surprises', body: 'Week plans, datasets and the final review appear as cards in the chat. Nothing is submitted until you press the button on a card.' },
    { target: 'tasks-panel', title: 'Background tasks', body: 'Runs keep going here while you chat or visit other pages.' },
    { target: 'start-over', title: 'Start over', body: 'Clears this conversation and the course draft. Runs already on the cluster keep going: you can still find them in Live Monitor.' },
  ],
  config: [
    { target: 'config-sections', title: 'Course parts', body: 'Move between the parts of the course here. The summary underneath shows what is set so far.' },
    { target: 'config-content', title: 'Edit the part you picked', body: 'Fill in the fields for this part. The ? buttons explain each field. In Weekly Modules, each week has its own tab.' },
    { target: 'config-export', title: 'Save the configuration', body: 'When you are done, download the file or send it to the cluster, then go on to Submit Job.' },
    { target: 'page-helper', title: 'Let the helper fill it in', body: 'Ask the helper to change fields for you, for example "make it 6 weeks for 9th graders".' },
  ],
  submit: [
    { target: 'job-cluster', title: 'Pick a config', body: 'Browse the configs you saved on Curriculum Config, or paste a path.' },
    { target: 'job-identity', title: 'Name the run', body: 'The name shows up in Live Monitor.' },
    { target: 'job-resources', title: 'Resources', body: 'GPUs, memory and the time limit. Leave these alone unless you were told otherwise.' },
    { target: 'submit-run', title: 'Submit', body: 'Sends the run to the supercomputer. You will be taken to Live Monitor to follow it.' },
    { target: 'job-payload', title: 'What gets sent', body: 'Exactly what this page sends, for anyone who wants to check.' },
  ],
  monitor: [
    { target: 'job-toolbar', title: 'Pick a run', body: 'Choose which of your runs to look at. It refreshes on its own.' },
    { target: 'pipeline-progress', title: 'Progress', body: 'Each stage of the run and each week of the course. Click a stage for details.' },
    { target: 'stage-diagnostics', title: 'What happened', body: 'Details for the selected stage, including why it failed if it did.' },
    { target: 'job-artifacts', title: 'Results', body: 'Download what the run produced. To run the course weeks again, use the rerun button at the top of the page once a run has ended.' },
  ],
  courses: [
    { target: 'courses-list', title: 'Finished courses', body: 'Every course run and revision that finished. Pick one to see its files.' },
    { target: 'student-packs', title: 'Student packs', body: 'One zip per week that students can unzip and run. The teacher pack also has the solution.' },
    { target: 'courses-files', title: 'Course files', body: 'Preview and download the lessons, slides and code the run made.' },
  ],
  files: [
    { target: 'files-places', title: 'Places', body: 'Your datasets, configuration files and run results, each in its own folder.' },
    { target: 'files-list', title: 'Your files', body: 'Open folders, preview files and download them. Deleting always asks first.' },
    { target: 'page-helper', title: 'Ask about your files', body: 'The helper can tell you what a file is for.' },
  ],
};
