import React, { useState, useEffect, useMemo } from 'react';
import { CONFIG_FIELD_GUIDE, type FieldGuideEntry } from '../data/configFieldGuide';
import { FieldHelpModal } from '../components/FieldHelpModal';
import { PageHeader } from '../components/ui';
import { getStoredToken } from '../utils/storage';
import { parseJwt } from '../utils/jwt';
import { cleanTapisUsername } from '../utils/format';
import {
  fetchAvailableDatasets,
  fetchSystemRootDir,
  type TapisDatasetItem,
} from '../services/tapis';
import {
  PRESETS,
  DEFAULT_PRESET_KEY,
  type CurriculumModule,
  type CurriculumResource,
} from '../presets';
import { DEFAULT_LLM_MODELS, generateCurriculumYaml } from '../utils/yamlGenerator';
import { fieldsTool, useScreenReport } from '../utils/assistant/screen';
import { DEFAULT_DRAFT, editWeek, setWeek, setWeekPlan } from '../utils/assistant/draft';
import { TOOL_DEFINITIONS } from '../utils/assistant/toolDefs';
import {
  CourseDataSection,
  PipelineToolsSection,
  CurriculumSyllabusSection,
  WeeklyModulesSection,
  LabExecutionSection,
  ConfigYamlPreview,
  CapsuleNav,
  type SectionTab,
} from '../components/config';

interface ConfigPageProps {
  onNavigateToSubmit?: () => void;
  initialPresetKey?: string;
}

export const ConfigPage: React.FC<ConfigPageProps> = ({ onNavigateToSubmit, initialPresetKey }) => {
  const token = getStoredToken();
  const decoded = token ? parseJwt(token) : null;
  const username = decoded?.payload['tapis/username'] || (decoded?.payload.sub as string) || '';
  const cleanUsername = cleanTapisUsername(username);

  const [activeSection, setActiveSection] = useState<SectionTab>('project');
  const [activeHelpField, setActiveHelpField] = useState<FieldGuideEntry | null>(null);

  // Scanned cluster datasets & dynamic system root directory
  const [availableDatasets, setAvailableDatasets] = useState<TapisDatasetItem[]>([]);
  const [systemRootDir, setSystemRootDir] = useState<string>('');
  const [isLoadingDatasets, setIsLoadingDatasets] = useState<boolean>(false);

  const loadDatasets = () => {
    if (token) {
      setIsLoadingDatasets(true);
      fetchSystemRootDir(token, 'expanse-tapis-static')
        .then((root) => {
          setSystemRootDir(root);
        })
        .catch(() => {});

      fetchAvailableDatasets(token, cleanUsername, 'expanse-tapis-static')
        .then((items) => {
          setAvailableDatasets(items);
        })
        .catch(() => {})
        .finally(() => {
          setIsLoadingDatasets(false);
        });
    }
  };

  useEffect(() => {
    loadDatasets();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, cleanUsername]);

  const defaultKey = initialPresetKey && PRESETS[initialPresetKey] ? initialPresetKey : DEFAULT_PRESET_KEY;
  const initialPreset = PRESETS[defaultKey];

  // 1. Course & Dataset
  const [selectedPreset, setSelectedPreset] = useState<string>(defaultKey);
  const [domain, setDomain] = useState<string>(initialPreset.domain);
  const [contextStatement, setContextStatement] = useState<string>(initialPreset.contextStatement);
  const useCase = 'educational_curriculum';
  const [datasetPath, setDatasetPath] = useState<string>(initialPreset.datasetPath);

  // 2. AI Vision Tools
  const [classificationActive, setClassificationActive] = useState<boolean>(true);
  const [classificationTask, setClassificationTask] = useState<string>(initialPreset.classificationTask);
  const [segmentationActive, setSegmentationActive] = useState<boolean>(true);
  const [segmentationPrompt, setSegmentationPrompt] = useState<string>(initialPreset.segmentationPrompt);
  const [xaiActive, setXaiActive] = useState<boolean>(false);

  // 3. Lab Execution Settings
  const device = 'cuda';
  const [batchSize, setBatchSize] = useState<number>(16);
  const [imageSize, setImageSize] = useState<number>(518);
  const [maxSamples, setMaxSamples] = useState<number | null>(null);
  const [seed, setSeed] = useState<number>(6767);
  const [pedagogyEval, setPedagogyEval] = useState<boolean>(true);

  // 4. Syllabus & Lessons
  const [subject, setSubject] = useState<string>(initialPreset.subject);
  const [targetLevel, setTargetLevel] = useState<string>(initialPreset.targetLevel || 'High School STEM (Grades 9-12)');
  const [modules, setModules] = useState<CurriculumModule[]>(initialPreset.modules);
  const [newObjectiveInputs, setNewObjectiveInputs] = useState<Record<number, string>>({});
  const [topicName, setTopicName] = useState<string>(initialPreset.topicName);
  const [topicDescription, setTopicDescription] = useState<string>(initialPreset.topicDescription);
  const [resources, setResources] = useState<CurriculumResource[]>(
    initialPreset.resources || [
      { name: 'Dataset Source', url: 'https://www.kaggle.com/datasets/fanconic/skin-cancer-malignant-vs-benign' },
      { name: 'DINOv2 Documentation', url: 'https://huggingface.co/docs/transformers/en/model_doc/dinov2' },
    ]
  );

  // Preset Selection Handler
  const handleSelectPreset = (presetKey: string) => {
    setSelectedPreset(presetKey);

    if (presetKey === 'custom') {
      setDomain('');
      setContextStatement('');
      setDatasetPath('');
      setSubject('');
      setTargetLevel('');
      setClassificationTask('');
      setSegmentationPrompt('');
      setClassificationActive(true);
      setSegmentationActive(false);
      setXaiActive(false);
      setTopicName('');
      setTopicDescription('');
      setModules([]);
      setResources([]);
      setNewObjectiveInputs({});
      setMaxSamples(null);
      return;
    }

    const preset = PRESETS[presetKey];
    if (!preset) return;

    setDomain(preset.domain);
    setContextStatement(preset.contextStatement);

    let dynamicDatasetPath = preset.datasetPath;
    if (preset.datasetFolder) {
      const matched = availableDatasets.find((d) => d.name === preset.datasetFolder);
      if (matched) {
        dynamicDatasetPath = matched.clusterPath;
      } else if (systemRootDir) {
        dynamicDatasetPath = `${systemRootDir}shared/smart_curriculum_designer_datasets/${preset.datasetFolder}`;
      }
    }
    setDatasetPath(dynamicDatasetPath);

    setSubject(preset.subject);
    setTargetLevel(preset.targetLevel || 'High School STEM (Grades 9-12)');
    setSegmentationPrompt(preset.segmentationPrompt);
    setClassificationTask(preset.classificationTask);
    setClassificationActive(true);
    setSegmentationActive(true);
    setXaiActive(false);
    setTopicName(preset.topicName);
    setTopicDescription(preset.topicDescription);
    setModules(JSON.parse(JSON.stringify(preset.modules)));
    setResources(JSON.parse(JSON.stringify(preset.resources || [])));
    setNewObjectiveInputs({});
  };

  useEffect(() => {
    if (initialPresetKey && PRESETS[initialPresetKey] && initialPresetKey !== selectedPreset) {
      handleSelectPreset(initialPresetKey);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPresetKey]);

  // Field Help Modal Opener
  const renderHelpBtn = (key: string) => {
    const entry = CONFIG_FIELD_GUIDE[key];
    if (!entry) return null;
    return (
      <button
        type="button"
        className="help-icon-btn"
        onClick={() => setActiveHelpField(entry)}
        title={`Learn about ${entry.title}`}
        aria-label={`Help for ${entry.title}`}
      >
        ?
      </button>
    );
  };

  // Dynamic Module Actions
  const handleAddModule = (weekNumber: number) => {
    const newModuleId = `custom_module_${modules.length + 1}`;
    setModules([
      ...modules,
      {
        id: newModuleId,
        title: `Custom Lesson ${modules.length + 1}`,
        week: weekNumber,
        context: 'Implement hands-on coding exercise and analyze model outputs.',
        difficulty: 'Intermediate',
        learning_outcomes: [
          'Analyze domain dataset features and implement Python processing milestones.',
          'Evaluate model performance metrics and interpret visual predictions.',
        ],
      },
    ]);
  };

  const handleRemoveModule = (index: number) => {
    setModules(modules.filter((_, idx) => idx !== index));
  };

  const handleUpdateModule = (index: number, field: keyof CurriculumModule, value: string | number | undefined) => {
    setModules(
      modules.map((m, idx) => {
        if (idx !== index) return m;
        const updated = { ...m, [field]: value };
        if (field === 'title') {
          const autoId = String(value)
            .toLowerCase()
            .replace(/[^a-z0-9]+/g, '_')
            .replace(/^_+|_+$/g, '');
          if (autoId) updated.id = autoId;
        }
        return updated;
      })
    );
  };

  const handleAddLearningOutcome = (moduleIndex: number, outcomeText: string) => {
    const trimmed = outcomeText.trim();
    if (!trimmed) return;
    setModules(
      modules.map((m, idx) => {
        if (idx !== moduleIndex) return m;
        const currentOutcomes = m.learning_outcomes || [];
        return {
          ...m,
          learning_outcomes: [...currentOutcomes, trimmed],
        };
      })
    );
  };

  const handleRemoveLearningOutcome = (moduleIndex: number, outcomeIndex: number) => {
    setModules(
      modules.map((m, idx) => {
        if (idx !== moduleIndex) return m;
        return {
          ...m,
          learning_outcomes: (m.learning_outcomes || []).filter((_, oIdx) => oIdx !== outcomeIndex),
        };
      })
    );
  };

  // Dynamic Resource Actions
  const handleAddResource = () => {
    setResources([
      ...resources,
      { name: `Resource ${resources.length + 1}`, url: 'https://' },
    ]);
  };

  const handleRemoveResource = (index: number) => {
    setResources(resources.filter((_, idx) => idx !== index));
  };

  const handleUpdateResource = (index: number, field: keyof CurriculumResource, value: string) => {
    setResources(
      resources.map((r, idx) => (idx === index ? { ...r, [field]: value } : r))
    );
  };

  // Memoized Live YAML Generation
  const yamlOutput = useMemo(() => {
    return generateCurriculumYaml({
      domain,
      contextStatement,
      useCase,
      datasetPath,
      outputPath: './outputs',
      classificationActive,
      classificationTask,
      segmentationActive,
      segmentationPrompt,
      xaiActive,
      device,
      batchSize,
      imageSize,
      maxSamples,
      seed,
      llmModels: DEFAULT_LLM_MODELS,
      pedagogyEval,
      subject,
      targetLevel,
      modules,
      topicName,
      topicDescription,
      resources,
    });
  }, [
    domain,
    contextStatement,
    useCase,
    datasetPath,
    classificationActive,
    classificationTask,
    segmentationActive,
    segmentationPrompt,
    xaiActive,
    device,
    batchSize,
    imageSize,
    maxSamples,
    seed,
    pedagogyEval,
    subject,
    targetLevel,
    modules,
    topicName,
    topicDescription,
    resources,
  ]);

  const weeksCount = useMemo(() => new Set(modules.map((m) => m.week)).size, [modules]);
  const datasetDisplayName = useMemo(() => {
    const clean = datasetPath.replace(/\/+$/, '');
    return clean ? clean.split('/').pop() || clean : '';
  }, [datasetPath]);

  // What the page helper may change here: form fields only (saving or submitting stays with the educator's buttons)
  const configFields = fieldsTool('set_config_fields', 'Change fields of the course configuration form on this page. Only the fields you pass change.', {
    domain: { type: 'string', maxLength: 200, description: 'Topic area of the images', set: setDomain },
    contextStatement: { type: 'string', maxLength: 2000, description: 'What the course is about', set: setContextStatement },
    subject: { type: 'string', maxLength: 200, set: setSubject },
    targetLevel: { type: 'string', maxLength: 100, description: 'Student level, e.g. "Grade 10"', set: setTargetLevel },
    datasetPath: { type: 'string', maxLength: 500, description: 'Cluster path of the image dataset', set: setDatasetPath },
    topicName: { type: 'string', maxLength: 200, set: setTopicName },
    topicDescription: { type: 'string', maxLength: 1000, set: setTopicDescription },
    classificationActive: { type: 'boolean', set: setClassificationActive },
    classificationTask: { type: 'string', maxLength: 500, description: 'What the classifier tells apart', set: setClassificationTask },
    segmentationActive: { type: 'boolean', set: setSegmentationActive },
    segmentationPrompt: { type: 'string', maxLength: 500, description: 'What to outline in each image', set: setSegmentationPrompt },
    xaiActive: { type: 'boolean', description: 'Attention and Grad-CAM heatmaps', set: setXaiActive },
    pedagogyEval: { type: 'boolean', description: 'Score the generated lessons after the run', set: setPedagogyEval },
    batchSize: { type: 'integer', minimum: 1, maximum: 256, set: setBatchSize },
    seed: { type: 'integer', minimum: 0, maximum: 2147483647, set: setSeed },
  });
  const weekTools = TOOL_DEFINITIONS.filter((d) => ['set_week_plan', 'set_week', 'edit_week'].includes(d.function.name));
  const sectionTool = {
    type: 'function',
    function: {
      name: 'open_config_section',
      description: 'Switch the page to one of its sections so the educator sees what you are talking about.',
      parameters: { type: 'object', properties: { section: { type: 'string', enum: ['project', 'curriculum', 'modules', 'execution'] } }, required: ['section'] },
    },
  };
  useScreenReport('Curriculum Config', { openSection: activeSection, generatedYaml: yamlOutput }, {
    definitions: [configFields.definition, ...weekTools, sectionTool],
    run: (name, args) => {
      if (name === 'set_config_fields') return configFields.run(args);
      if (name === 'open_config_section') {
        const section = args.section as SectionTab;
        if (!['project', 'curriculum', 'modules', 'execution'].includes(section)) return { ok: false, errors: ['unknown section'] };
        setActiveSection(section);
        return { ok: true };
      }
      // Same validation as the Assistant's week plan, applied to this page's modules
      const base = { ...DEFAULT_DRAFT, modules };
      const r =
        name === 'set_week_plan' ? setWeekPlan(base, args.modules)
        : name === 'set_week' ? setWeek(base, Number(args.week), args.modules)
        : editWeek(base, Number(args.week), args.patch, args.module === undefined ? undefined : Number(args.module));
      if (r.ok) {
        setModules(r.draft.modules);
        setActiveSection('modules');
      }
      return { ok: r.ok, errors: r.errors };
    },
  });

  return (
    <div className="page-container">
      {/* Header with Export & Submit Actions */}
      <PageHeader
        title="Curriculum Designer Studio"
        description="Configure an AI vision pipeline and multi-week curriculum, then export to Tapis or download the YAML."
        actions={
          <ConfigYamlPreview
            yamlContent={yamlOutput}
            defaultConfigName={selectedPreset !== 'custom' ? `${selectedPreset}_config` : 'curriculum_config'}
            onNavigateToSubmit={onNavigateToSubmit}
          />
        }
      />

      {/* Left Stepper Rail + Borderless Main Canvas */}
      <div className="config-studio-layout">
        <CapsuleNav
          activeSection={activeSection}
          onSelectSection={setActiveSection}
          modulesCount={modules.length}
          summary={{
            domain,
            datasetName: datasetDisplayName,
            weeksCount,
            modulesCount: modules.length,
          }}
        />

        <div className="flex-1" data-tour="config-content">
          {/* Section 1: Course & Data (left) + AI Vision Tools (right) */}
          {activeSection === 'project' && (
            <div className="config-two-col">
              <div className="card">
                <CourseDataSection
                  selectedPreset={selectedPreset}
                  onSelectPreset={handleSelectPreset}
                  domain={domain}
                  onChangeDomain={setDomain}
                  contextStatement={contextStatement}
                  onChangeContextStatement={setContextStatement}
                  datasetPath={datasetPath}
                  onChangeDatasetPath={setDatasetPath}
                  availableDatasets={availableDatasets}
                  systemRootDir={systemRootDir}
                  isLoadingDatasets={isLoadingDatasets}
                  onOpenUrlTransferModal={loadDatasets}
                  renderHelpBtn={renderHelpBtn}
                />
              </div>
              <div className="card">
                <PipelineToolsSection
                  classificationActive={classificationActive}
                  onChangeClassificationActive={setClassificationActive}
                  classificationTask={classificationTask}
                  onChangeClassificationTask={setClassificationTask}
                  segmentationActive={segmentationActive}
                  onChangeSegmentationActive={setSegmentationActive}
                  segmentationPrompt={segmentationPrompt}
                  onChangeSegmentationPrompt={setSegmentationPrompt}
                  xaiActive={xaiActive}
                  onChangeXaiActive={setXaiActive}
                  renderHelpBtn={renderHelpBtn}
                />
              </div>
            </div>
          )}

          {/* Section 2: Course Syllabus & Resources */}
          {activeSection === 'curriculum' && (
            <div className="card">
              <CurriculumSyllabusSection
                subject={subject}
                onChangeSubject={setSubject}
                targetLevel={targetLevel}
                onChangeTargetLevel={setTargetLevel}
                topicName={topicName}
                onChangeTopicName={setTopicName}
                topicDescription={topicDescription}
                onChangeTopicDescription={setTopicDescription}
                resources={resources}
                onAddResource={handleAddResource}
                onRemoveResource={handleRemoveResource}
                onUpdateResource={handleUpdateResource}
                renderHelpBtn={renderHelpBtn}
              />
            </div>
          )}

          {/* Section 3: Dedicated Weekly Labs & Modules Workspace (borderless, week cards sit directly on canvas) */}
          {activeSection === 'modules' && (
            <WeeklyModulesSection
              modules={modules}
              onAddModule={handleAddModule}
              onRemoveModule={handleRemoveModule}
              onUpdateModule={handleUpdateModule}
              onAddLearningOutcome={handleAddLearningOutcome}
              onRemoveLearningOutcome={handleRemoveLearningOutcome}
              newObjectiveInputs={newObjectiveInputs}
              setNewObjectiveInputs={setNewObjectiveInputs}
              renderHelpBtn={renderHelpBtn}
              domain={domain}
              contextStatement={contextStatement}
              subject={subject}
              targetLevel={targetLevel}
              token={token}
            />
          )}

          {/* Section 4: Lab Execution Settings */}
          {activeSection === 'execution' && (
            <div className="card">
              <LabExecutionSection
                pedagogyEval={pedagogyEval}
                onChangePedagogyEval={setPedagogyEval}
                batchSize={batchSize}
                onChangeBatchSize={setBatchSize}
                imageSize={imageSize}
                onChangeImageSize={setImageSize}
                maxSamples={maxSamples}
                onChangeMaxSamples={setMaxSamples}
                seed={seed}
                onChangeSeed={setSeed}
                renderHelpBtn={renderHelpBtn}
              />
            </div>
          )}
        </div>
      </div>

      {/* Field Level Guided Documentation Modal */}
      {activeHelpField && (
        <FieldHelpModal
          entry={activeHelpField}
          onClose={() => setActiveHelpField(null)}
        />
      )}
    </div>
  );
};
