import React from 'react';
import { Routes, Route, Navigate, useLocation } from 'react-router-dom';
import MainLayout from './layouts/MainLayout';
import Dashboard from './pages/Dashboard';
import AtomicReceive from './pages/AtomicReceive';
import AskedFor from './pages/AskedFor';
import WorkOrders from './pages/WorkOrders';
import RoutingMapManagement from './pages/admin/RoutingMapManagement';
import SampleTypeTransitionsManagement from './pages/admin/SampleTypeTransitionsManagement';
import SchemaTables from './pages/admin/schema/SchemaTables';
import SchemaColumns from './pages/admin/schema/SchemaColumns';
import SchemaLayouts from './pages/admin/schema/SchemaLayouts';
import SchemaPrivileges from './pages/admin/schema/SchemaPrivileges';
import SchemaRelations from './pages/admin/schema/SchemaRelations';
import SamplesManagement from './pages/SamplesManagement';
import TestsManagement from './pages/TestsManagement';
import ContainerManagement from './pages/ContainerManagement';
import BatchManagement from './pages/BatchManagement';
import ResultsManagement from './pages/ResultsManagement';
import Login from './pages/Login';
import ForgotPassword from './pages/ForgotPassword';
import ResetPassword from './pages/ResetPassword';
import ChangePassword from './pages/ChangePassword';
import AdminOverview from './pages/admin/AdminOverview';
import ListsAdmin from './pages/admin/ListsAdmin';
import ContainerTypesManagement from './pages/admin/ContainerTypesManagement';
import UnitsManagement from './pages/admin/UnitsManagement';
import InstrumentCatalogManagement from './pages/admin/InstrumentCatalogManagement';
import ReagentsManagement from './pages/admin/ReagentsManagement';
import DataParsersManagement from './pages/admin/DataParsersManagement';
import UsersManagement from './pages/admin/UsersManagement';
import RolesManagement from './pages/admin/RolesManagement';
import AdminAnalysesManagement from './pages/admin/AnalysesManagement';
import TestBatteriesManagement from './pages/admin/TestBatteriesManagement';
import AdminAnalytesManagement from './pages/admin/AnalytesManagement';
import AnalysisAnalytesConfig from './pages/admin/AnalysisAnalytesConfig';
import HelpManagement from './pages/admin/HelpManagement';
import WorkflowTemplatesManagement from './pages/admin/WorkflowTemplatesManagement';
import ConfiguringAgentSettings from './pages/admin/ConfiguringAgentSettings';
import ConfiguringAgentRun from './pages/admin/ConfiguringAgentRun';
import ClientProjects from './pages/ClientProjects';
import ClientsManagement from './pages/ClientsManagement';
import ProjectsManagement from './pages/ProjectsManagement';
import AnalysesManagement from './pages/AnalysesManagement';
import AnalytesManagement from './pages/AnalytesManagement';
import ExperimentsManagement from './pages/ExperimentsManagement';
import ProcessesManagement from './pages/ProcessesManagement';
import ExperimentTemplatesManagement from './pages/ExperimentTemplatesManagement';
import RunsManagement from './pages/RunsManagement';
import LimsRunDetail from './pages/LimsRunDetail';
import CurveCurator from './pages/DoseResponse/CurveCurator';
import HelpPage from './pages/HelpPage';
import { useUser } from './contexts/UserContext';
import LabTimezoneSetup from './pages/LabTimezoneSetup';
import LabTimezoneBlocked from './pages/LabTimezoneBlocked';

function AppRoutes() {
  const { user, hasPermission } = useUser();

  return (
    <MainLayout>
      <Routes>
        {/* Root redirect */}
        <Route path="/" element={<Navigate to="/dashboard" replace />} />

        {/* Core Features Routes */}
        <Route path="/dashboard" element={<Dashboard />} />
        <Route
          path="/receive"
          element={
            hasPermission('sample:create') ? (
              <AtomicReceive />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route path="/accessioning" element={<Navigate to="/receive" replace />} />
        <Route
          path="/asked-for"
          element={
            hasPermission('sample:read') || hasPermission('test:assign') ? (
              <AskedFor />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/work-orders"
          element={
            hasPermission('sample:read') || hasPermission('experiment:manage') ? (
              <WorkOrders />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/samples"
          element={
            hasPermission('sample:read') ? (
              <SamplesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/samples/:id"
          element={
            hasPermission('sample:update') ? (
              <SamplesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/tests"
          element={
            hasPermission('test:update') ? (
              <TestsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/tests/:id"
          element={
            hasPermission('test:update') ? (
              <TestsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/containers"
          element={
            hasPermission('sample:update') ? (
              <ContainerManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/containers/:id"
          element={
            hasPermission('sample:update') ? (
              <ContainerManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/batches"
          element={
            hasPermission('batch:manage') ? (
              <BatchManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/results"
          element={
            hasPermission('result:enter') ? (
              <ResultsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/client-projects"
          element={
            hasPermission('project:manage') || hasPermission('project:read') ? (
              <ClientProjects />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/clients"
          element={
            hasPermission('project:manage') || hasPermission('project:read') ? (
              <ClientsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/projects"
          element={
            hasPermission('project:manage') || hasPermission('project:read') ? (
              <ProjectsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/analyses"
          element={
            hasPermission('analysis:manage') ? (
              <AnalysesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/analytes"
          element={
            hasPermission('analysis:manage') ? (
              <AnalytesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        {/* Experiments section: experiment:manage for list/detail and templates */}
        <Route
          path="/experiments/templates"
          element={
            hasPermission('experiment:manage') ? (
              <ExperimentTemplatesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/experiments/processes/:id"
          element={
            hasPermission('experiment:manage') ? (
              <ProcessesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/experiments/processes"
          element={
            hasPermission('experiment:manage') ? (
              <ProcessesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/experiments/:id"
          element={
            hasPermission('experiment:manage') ? (
              <ExperimentsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/experiments"
          element={
            hasPermission('experiment:manage') ? (
              <ExperimentsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        {/* Experiment Runs */}
        <Route
          path="/runs"
          element={
            hasPermission('experiment:manage') ? (
              <RunsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/runs/:runId"
          element={
            hasPermission('experiment:manage') ? (
              <LimsRunDetail />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/runs/:runId/dose-response"
          element={
            hasPermission('experiment:manage') ? (
              <CurveCurator />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route path="/help" element={<HelpPage />} />

        {/* Admin Routes */}
        <Route
          path="/admin"
          element={
            hasPermission('config:edit') ? (
              <AdminOverview />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/lists"
          element={
            hasPermission('config:edit') ? (
              <ListsAdmin />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/container-types"
          element={
            hasPermission('config:edit') ? (
              <ContainerTypesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/units"
          element={
            hasPermission('config:edit') ? (
              <UnitsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/instruments"
          element={
            hasPermission('config:edit') ? (
              <InstrumentCatalogManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/instrument-maintenance"
          element={
            user?.role === 'Administrator' || user?.role === 'Lab Manager' ? (
              <InstrumentCatalogManagement maintenanceOnly />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/instrument-events"
          element={
            hasPermission('experiment:manage') ? (
              <InstrumentCatalogManagement eventsOnly />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/reagents"
          element={
            hasPermission('config:edit') ? (
              <ReagentsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/data-parsers"
          element={
            hasPermission('config:edit') ? (
              <DataParsersManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/users"
          element={
            hasPermission('config:edit') || hasPermission('user:manage') ? (
              <UsersManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/roles"
          element={
            hasPermission('config:edit') || hasPermission('user:manage') ? (
              <RolesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/analyses"
          element={
            hasPermission('config:edit') || hasPermission('test:configure') ? (
              <AdminAnalysesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/analyses/:analysisId/analytes"
          element={
            hasPermission('config:edit') || hasPermission('test:configure') ? (
              <AnalysisAnalytesConfig />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/analytes"
          element={
            hasPermission('config:edit') || hasPermission('test:configure') ? (
              <AdminAnalytesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/test-batteries"
          element={
            hasPermission('config:edit') || hasPermission('test:configure') ? (
              <TestBatteriesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        {/* Custom Fields is gone: a field is a column on a table. Old bookmarks land on Schema. */}
        <Route
          path="/admin/custom-fields"
          element={<Navigate to="/admin/schema/tables?from=custom-fields" replace />}
        />
        <Route
          path="/admin/help"
          element={
            hasPermission('config:edit') ? (
              <HelpManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/routing-map"
          element={
            hasPermission('config:edit') ? (
              <RoutingMapManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/schema/tables"
          element={
            hasPermission('schema:edit') || hasPermission('layout:edit') ? (
              <SchemaTables />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/schema/columns"
          element={
            hasPermission('schema:edit') || hasPermission('layout:edit') ? (
              <SchemaColumns />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/schema/layouts"
          element={
            hasPermission('schema:edit') || hasPermission('layout:edit') ? (
              <SchemaLayouts />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/schema/privileges"
          element={
            hasPermission('schema:edit') ? (
              <SchemaPrivileges />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/schema/relations"
          element={
            hasPermission('schema:edit') ? (
              <SchemaRelations />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/sample-type-transitions"
          element={
            hasPermission('config:edit') ? (
              <SampleTypeTransitionsManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/settings/configuring-agent"
          element={
            hasPermission('config:edit') ? (
              <ConfiguringAgentSettings />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/configuring-agent"
          element={
            hasPermission('config:edit') ? (
              <ConfiguringAgentRun />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
        <Route
          path="/admin/workflow-templates"
          element={
            hasPermission('config:edit') ? (
              <WorkflowTemplatesManagement />
            ) : (
              <Navigate to="/dashboard" replace />
            )
          }
        />
      </Routes>
    </MainLayout>
  );
}

function App() {
  const { user, loading, mustChangePassword, timezoneConfigured, isAdmin } = useUser();
  const location = useLocation();

  // These pages stay reachable with no session. A reset link must not bounce to login.
  if (location.pathname === '/forgot-password') {
    return <ForgotPassword />;
  }
  if (location.pathname === '/reset-password') {
    return <ResetPassword />;
  }

  if (loading) {
    return <div>Loading...</div>;
  }

  if (!user) {
    return <Login />;
  }

  if (mustChangePassword) {
    return <ChangePassword />;
  }

  if (!timezoneConfigured) {
    if (isAdmin()) {
      return <LabTimezoneSetup />;
    }
    return <LabTimezoneBlocked />;
  }

  return <AppRoutes />;
}

export default App;
