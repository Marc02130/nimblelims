import React, { useState } from 'react';
import {
  Drawer,
  Box,
  List,
  ListItem,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Divider,
  Typography,
  Accordion,
  AccordionSummary,
  AccordionDetails,
  useTheme,
  useMediaQuery,
  Toolbar,
  Tooltip,
} from '@mui/material';
import {
  Dashboard as DashboardIcon,
  Science as ScienceIcon,
  Inventory as InventoryIcon,
  ViewList as ViewListIcon,
  Assessment as AssessmentIcon,
  Settings as SettingsIcon,
  SettingsApplications as SettingsApplicationsIcon,
  ExpandMore,
  People,
  Security,
  Biotech,
  BatteryChargingFull,
  Business as BusinessIcon,
  Tune as TuneIcon,
  Help as HelpIcon,
  Straighten as StraightenIcon,
  Folder as FolderIcon,
  AccountTree as AccountTreeIcon,
  AssignmentOutlined as AssignmentOutlinedIcon,
  AssignmentTurnedIn as AssignmentTurnedInIcon,
  PrecisionManufacturing as PrecisionManufacturingIcon,
} from '@mui/icons-material';
import { useNavigate, useLocation } from 'react-router-dom';
import { useUser } from '../contexts/UserContext';
import Logo from './Logo';
import { adminNavItems as adminNavItemsFromMainNav } from './MainNav';

const DRAWER_WIDTH = 240;
const DRAWER_WIDTH_COLLAPSED = 56;

interface SidebarProps {
  mobileOpen: boolean;
  onMobileClose: () => void;
  collapsed?: boolean;
}

interface NavItem {
  text: string;
  path: string;
  icon: React.ReactNode;
  permission?: string;
  exact?: boolean;
}

interface AdminNavItem {
  text: string;
  path: string;
  icon: React.ReactNode;
  exact?: boolean;
}

// Helper to check if current path is in Lab Mgmt section (excludes Experiments - has its own accordion)
const isLabMgmtRoute = (pathname: string): boolean => {
  return pathname.startsWith('/clients') ||
    pathname.startsWith('/projects') ||
    pathname.startsWith('/client-projects') ||
    pathname.startsWith('/analyses') ||
    pathname.startsWith('/analytes');
};

// Helper to check if current path is in Experiments section
const isExperimentsRoute = (pathname: string): boolean => {
  return (
    pathname.startsWith('/experiments') ||
    pathname.startsWith('/runs') ||
    pathname.startsWith('/work-orders')
  );
};

const isSampleMgmtRoute = (pathname: string): boolean => {
  return (
    pathname.startsWith('/receive') ||
    pathname.startsWith('/asked-for') ||
    pathname.startsWith('/samples') ||
    pathname.startsWith('/tests') ||
    pathname.startsWith('/containers') ||
    pathname.startsWith('/batches') ||
    pathname.startsWith('/results')
  );
};

const Sidebar: React.FC<SidebarProps> = ({ mobileOpen, onMobileClose, collapsed = false }) => {
  const { user, hasPermission } = useUser();
  const navigate = useNavigate();
  const location = useLocation();
  const theme = useTheme();
  // Mobile breakpoint: <600px (sm breakpoint)
  const isMobile = useMediaQuery(theme.breakpoints.down('sm'));
  const [adminExpanded, setAdminExpanded] = useState(
    location.pathname.startsWith('/admin')
  );
  const [labMgmtExpanded, setLabMgmtExpanded] = useState(
    isLabMgmtRoute(location.pathname)
  );
  const [experimentsExpanded, setExperimentsExpanded] = useState(
    isExperimentsRoute(location.pathname)
  );
  const [sampleMgmtExpanded, setSampleMgmtExpanded] = useState(
    isSampleMgmtRoute(location.pathname)
  );

  // Collapse accordions when sidebar collapses
  React.useEffect(() => {
    if (collapsed) {
      setAdminExpanded(false);
      setLabMgmtExpanded(false);
      setExperimentsExpanded(false);
      setSampleMgmtExpanded(false);
    }
  }, [collapsed]);

  // Core Features navigation items (Dashboard and Help at top)
  const coreItems: NavItem[] = [
    {
      text: 'Dashboard',
      path: '/dashboard',
      icon: <DashboardIcon />,
      exact: true,
    },
    {
      text: 'Help',
      path: '/help',
      icon: <HelpIcon />,
      // No permission required - visible to all users
    },
  ]

  // Lab Mgmt navigation items
  interface SampleMgmtNavItem {
    text: string;
    path: string;
    icon: React.ReactNode;
    permission?: string;
    anyPermissions?: string[];
  }

  const SampleMgmtItems: SampleMgmtNavItem[] = [
    {
      text: 'Receive',
      path: '/receive',
      icon: <ScienceIcon />,
      permission: 'sample:create',
    },
    {
      text: 'Asked-for',
      path: '/asked-for',
      icon: <AssignmentOutlinedIcon />,
      anyPermissions: ['sample:read', 'test:assign'],
    },
    {
      text: 'Samples',
      path: '/samples',
      icon: <ScienceIcon />,
      permission: 'sample:read',
    },
    {
      text: 'Tests',
      path: '/tests',
      icon: <Biotech />,
      permission: 'test:update',
    },
    {
      text: 'Containers',
      path: '/containers',
      icon: <InventoryIcon />,
      permission: 'sample:update',
    },
    {
      text: 'Batches',
      path: '/batches',
      icon: <ViewListIcon />,
      permission: 'batch:manage',
    },
    {
      text: 'Results',
      path: '/results',
      icon: <AssessmentIcon />,
      permission: 'result:enter',
    },
  ];

  // Lab Mgmt navigation items
  interface LabMgmtNavItem {
    text: string;
    path: string;
    icon: React.ReactNode;
    tooltip?: string;
    ariaLabel?: string;
    exact?: boolean;
    permission?: string;
  }

  const labMgmtItems: LabMgmtNavItem[] = [
    {
      text: 'Projects',
      path: '/projects',
      icon: <FolderIcon />,
      tooltip: 'Internal Projects',
      ariaLabel: 'Internal Projects',
    },
    {
      text: 'Clients',
      path: '/clients',
      icon: <People />,
    },
    {
      text: 'Client Proj',
      path: '/client-projects',
      icon: <ViewListIcon />,
      tooltip: 'Client Projects',
      ariaLabel: 'Client Projects',
    },
    {
      text: 'Analyses',
      path: '/analyses',
      icon: <Biotech />,
      tooltip: 'Analysis Methods',
      ariaLabel: 'Analysis Methods',
      permission: 'analysis:manage',
    },
    {
      text: 'Analytes',
      path: '/analytes',
      icon: <ScienceIcon />,
      tooltip: 'Measurable Analytes',
      ariaLabel: 'Measurable Analytes',
      permission: 'analysis:manage',
    },
  ];

  // Experiments section: own accordion (experiment:manage). Templates sub-item: same permission (experiment:manage)
  interface ExperimentsNavItem {
    text: string;
    path: string;
    icon: React.ReactNode;
    tooltip?: string;
    /** If set, item is shown when hasPermission('experiment_template:manage') || hasPermission('config:edit') */
    templatesOnly?: boolean;
  }
  const experimentItems: ExperimentsNavItem[] = [
    { text: 'All Experiments', path: '/experiments', icon: <Biotech />, tooltip: 'Experiments' },
    { text: 'Work Orders', path: '/work-orders', icon: <AssignmentTurnedInIcon />, tooltip: 'Routed work orders' },
    { text: 'Processes', path: '/experiments/processes', icon: <AccountTreeIcon />, tooltip: 'ELN process definitions and instances (not LimsRun checklists)' },
    { text: 'Experiment Templates', path: '/experiments/templates', icon: <ViewListIcon />, tooltip: 'Experiment template definitions', templatesOnly: true },
    { text: 'Runs', path: '/runs', icon: <AssessmentIcon />, tooltip: 'LIMS Runs (analysis / instrument) — not ELN Experiments' },
  ];

  // Admin navigation items from MainNav (Field Management using lists + FieldDefinitions; legacy Custom Attributes and Name Templates sidebar links removed per requirements)
  const adminItems: AdminNavItem[] = adminNavItemsFromMainNav;

  const handleNavigation = (path: string) => {
    navigate(path);
    if (isMobile) {
      onMobileClose();
    }
    // Auto-expand accordions if collapsed sidebar and navigating to accordion item
    if (collapsed) {
      if (path.startsWith('/admin')) {
        setAdminExpanded(true);
      } else if (isLabMgmtRoute(path)) {
        setLabMgmtExpanded(true);
      } else if (isExperimentsRoute(path)) {
        setExperimentsExpanded(true);
      } else if (isSampleMgmtRoute(path)) {
        setSampleMgmtExpanded(true);
      }
    }
  };

  // Logout is handled in MainLayout AppBar

  const isActive = (path: string, exact?: boolean): boolean => {
    if (exact) {
      return location.pathname === path;
    }
    return location.pathname.startsWith(path);
  };

  const canManageInstrumentSchedules =
    user?.role === 'Administrator' || user?.role === 'Lab Manager';
  const hasAdminAccess = hasPermission('config:edit');
  const hasLabMgmtAccess =
    hasPermission('project:manage') ||
    hasPermission('project:read') ||
    hasPermission('analysis:manage');
  const hasExperimentsAccess = hasPermission('experiment:manage');
  const hasExperimentTemplatesAccess = hasPermission('experiment:manage');
  const hasSampleMgmtAccess = 
    hasPermission('sample:create') ||
    hasPermission('sample:read') ||
    hasPermission('sample:update') ||
    hasPermission('test:update') ||
    hasPermission('test:assign') ||
    hasPermission('batch:manage') ||
    hasPermission('result:enter');

  /*
   * Permission / role visibility (sidebar sections):
   * - Core Features: all authenticated (Dashboard, Help).
   * - Sample Mgmt: any of sample:create, sample:read, sample:update, test:update, test:assign, batch:manage, result:enter.
   * - Experiments: experiment:manage (section + All Experiments + Experiment Templates sub-items).
   * - Lab Mgmt: any of project:manage, project:read, analysis:manage.
   * - Admin: config:edit.
   */

  // Update accordion expanded states when route changes
  React.useEffect(() => {
    setAdminExpanded(location.pathname.startsWith('/admin'));
    setLabMgmtExpanded(isLabMgmtRoute(location.pathname));
    setExperimentsExpanded(isExperimentsRoute(location.pathname));
    setSampleMgmtExpanded(isSampleMgmtRoute(location.pathname));
  }, [location.pathname]);

  const drawerContent = (
    <Box sx={{ display: 'flex', flexDirection: 'column', height: '100%' }}>
      {/* Logo Section */}
      <Toolbar
        sx={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'flex-start',
          px: 2,
          minHeight: '64px !important',
        }}
      >
        <Box
          onClick={() => handleNavigation('/dashboard')}
          sx={{
            display: 'flex',
            alignItems: 'center',
            cursor: 'pointer',
            '&:hover': { opacity: 0.8 },
            justifyContent: collapsed ? 'center' : 'flex-start',
          }}
          aria-label="Navigate to dashboard"
        >
          <Logo sx={{ mr: collapsed ? 0 : 1, fontSize: 32 }} />
          {!collapsed && (
            <Typography variant="h6" noWrap component="div">
              NimbleLIMS
            </Typography>
          )}
        </Box>
      </Toolbar>
      <Divider />

      {/* Core Features Section */}
      <List
        component="nav"
        aria-label="core features navigation"
        sx={{ flexGrow: 1, overflow: 'auto' }}
      >
        {!collapsed && (
          <ListItem disablePadding>
            <Typography
              variant="overline"
              sx={{ px: 2, py: 1, fontWeight: 600, color: 'text.secondary' }}
            >
              Core Features
            </Typography>
          </ListItem>
        )}
        {coreItems
          .filter((item) => !item.permission || hasPermission(item.permission))
          .map((item) => {
            const active = isActive(item.path, item.exact);
            const listItemButton = (
              <ListItemButton
                selected={active}
                onClick={() => handleNavigation(item.path)}
                aria-label={`Navigate to ${item.text}`}
                aria-current={active ? 'page' : undefined}
                sx={{
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  minHeight: 48,
                }}
              >
                <ListItemIcon
                  sx={{
                    color: active ? 'primary.main' : 'inherit',
                    minWidth: collapsed ? 0 : 40,
                    justifyContent: 'center',
                  }}
                >
                  {item.icon}
                </ListItemIcon>
                {!collapsed && <ListItemText primary={item.text} />}
              </ListItemButton>
            );
            
            return (
              <ListItem key={item.text} disablePadding>
                {collapsed ? (
                  <Tooltip title={item.text} placement="right" arrow>
                    {listItemButton}
                  </Tooltip>
                ) : (
                  listItemButton
                )}
              </ListItem>
            );
          })}
        {/* Show message if no core items are visible */}
        {canManageInstrumentSchedules && (() => {
          const active = isActive('/instrument-maintenance');
          const listItemButton = (
            <ListItemButton
              selected={active}
              onClick={() => handleNavigation('/instrument-maintenance')}
              aria-label="Navigate to Instrument maintenance"
              aria-current={active ? 'page' : undefined}
              sx={{
                justifyContent: collapsed ? 'center' : 'flex-start',
                minHeight: 48,
              }}
            >
              <ListItemIcon
                sx={{
                  color: active ? 'primary.main' : 'inherit',
                  minWidth: collapsed ? 0 : 40,
                  justifyContent: 'center',
                }}
              >
                <PrecisionManufacturingIcon />
              </ListItemIcon>
              {!collapsed && <ListItemText primary="Instrument maintenance" />}
            </ListItemButton>
          );
          return (
            <ListItem key="instrument-maintenance" disablePadding>
              {collapsed ? (
                <Tooltip title="Instrument maintenance" placement="right" arrow>
                  {listItemButton}
                </Tooltip>
              ) : (
                listItemButton
              )}
            </ListItem>
          );
        })()}
        {hasExperimentsAccess && (() => {
          const active = isActive('/instrument-events');
          const listItemButton = (
            <ListItemButton
              selected={active}
              onClick={() => handleNavigation('/instrument-events')}
              aria-label="Navigate to Maintenance events"
              aria-current={active ? 'page' : undefined}
              sx={{
                justifyContent: collapsed ? 'center' : 'flex-start',
                minHeight: 48,
              }}
            >
              <ListItemIcon
                sx={{
                  color: active ? 'primary.main' : 'inherit',
                  minWidth: collapsed ? 0 : 40,
                  justifyContent: 'center',
                }}
              >
                <PrecisionManufacturingIcon />
              </ListItemIcon>
              {!collapsed && <ListItemText primary="Maintenance events" />}
            </ListItemButton>
          );
          return (
            <ListItem key="instrument-events" disablePadding>
              {collapsed ? (
                <Tooltip title="Maintenance events" placement="right" arrow>
                  {listItemButton}
                </Tooltip>
              ) : (
                listItemButton
              )}
            </ListItem>
          );
        })()}
        {coreItems.filter((item) => !item.permission || hasPermission(item.permission)).length === 0 && (
          <ListItem disablePadding>
            <Typography variant="body2" sx={{ px: 2, py: 1, color: 'text.secondary', fontStyle: 'italic' }}>
              No items available
            </Typography>
          </ListItem>
        )}

        {/* Sample Management Section */}
        {hasSampleMgmtAccess && (
          <>
            <Divider sx={{ my: 1 }} />
            <Accordion
              expanded={sampleMgmtExpanded}
              onChange={(_, expanded) => setSampleMgmtExpanded(expanded)}
              sx={{
                boxShadow: 'none',
                '&:before': { display: 'none' },
                '&.Mui-expanded': { margin: 0 },
              }}
            >
              <AccordionSummary
                expandIcon={!collapsed ? <ExpandMore /> : null}
                aria-label="Sample Management section"
                aria-controls="sample-mgmt-navigation-content"
                sx={{
                  px: 2,
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  '& .MuiAccordionSummary-content': {
                    my: 0,
                    justifyContent: collapsed ? 'center' : 'flex-start',
                  },
                }}
              >
                <ListItemIcon sx={{ minWidth: collapsed ? 0 : 40, justifyContent: 'center' }}>
                  {collapsed ? (
                    <Tooltip title="Sample Management" placement="right" arrow>
                      <ScienceIcon
                        color={isSampleMgmtRoute(location.pathname) ? 'primary' : 'inherit'}
                      />
                    </Tooltip>
                  ) : (
                    <ScienceIcon
                      color={isSampleMgmtRoute(location.pathname) ? 'primary' : 'inherit'}
                    />
                  )}
                </ListItemIcon>
                {!collapsed && (
                  <Tooltip title="Sample Management" placement="right" arrow>
                    <Typography variant="body1" sx={{ fontWeight: 600 }}>
                      Sample Mgmt
                    </Typography>
                  </Tooltip>
                )}
              </AccordionSummary>
              <AccordionDetails sx={{ p: 0 }}>
                <List component="nav" aria-label="sample management navigation">
                  {SampleMgmtItems.filter((item) => {
                    if (item.anyPermissions?.length) {
                      return item.anyPermissions.some((p) => hasPermission(p));
                    }
                    return !item.permission || hasPermission(item.permission);
                  }).map((item) => {
                    const active = isActive(item.path);
                    const listItemButton = (
                      <ListItemButton
                        selected={active}
                        onClick={() => handleNavigation(item.path)}
                        sx={{ 
                          pl: collapsed ? 2 : 4,
                          justifyContent: collapsed ? 'center' : 'flex-start',
                          minHeight: 48,
                        }}
                        aria-label={`Navigate to ${item.text}`}
                        aria-current={active ? 'page' : undefined}
                      >
                        <ListItemIcon
                          sx={{
                            color: active ? 'primary.main' : 'inherit',
                            minWidth: collapsed ? 0 : 40,
                            justifyContent: 'center',
                          }}
                        >
                          {item.icon}
                        </ListItemIcon>
                        {!collapsed && <ListItemText primary={item.text} />}
                      </ListItemButton>
                    );
                    
                    return (
                      <ListItem key={item.path} disablePadding>
                        {collapsed ? (
                          <Tooltip title={item.text} placement="right" arrow>
                            {listItemButton}
                          </Tooltip>
                        ) : (
                          listItemButton
                        )}
                      </ListItem>
                    );
                  })}
                </List>
              </AccordionDetails>
            </Accordion>
          </>
        )}

        {/* Experiments Section (experiment:manage; includes Experiment Templates) */}
        {hasExperimentsAccess && (
          <>
            <Divider sx={{ my: 1 }} />
            <Accordion
              expanded={experimentsExpanded}
              onChange={(_, expanded) => setExperimentsExpanded(expanded)}
              sx={{
                boxShadow: 'none',
                '&:before': { display: 'none' },
                '&.Mui-expanded': { margin: 0 },
              }}
            >
              <AccordionSummary
                expandIcon={!collapsed ? <ExpandMore /> : null}
                aria-label="Experiments section"
                aria-controls="experiments-navigation-content"
                sx={{
                  px: 2,
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  '& .MuiAccordionSummary-content': {
                    my: 0,
                    justifyContent: collapsed ? 'center' : 'flex-start',
                  },
                }}
              >
                <ListItemIcon sx={{ minWidth: collapsed ? 0 : 40, justifyContent: 'center' }}>
                  {collapsed ? (
                    <Tooltip title="Experiments" placement="right" arrow>
                      <Biotech
                        color={isExperimentsRoute(location.pathname) ? 'primary' : 'inherit'}
                      />
                    </Tooltip>
                  ) : (
                    <Biotech
                      color={isExperimentsRoute(location.pathname) ? 'primary' : 'inherit'}
                    />
                  )}
                </ListItemIcon>
                {!collapsed && (
                  <Tooltip title="Experiments & Processes" placement="right" arrow>
                    <Typography variant="body1" sx={{ fontWeight: 600 }}>
                      Experiments
                    </Typography>
                  </Tooltip>
                )}
              </AccordionSummary>
              <AccordionDetails sx={{ p: 0 }}>
                <List component="nav" aria-label="experiments navigation">
                  {experimentItems
                    .filter((item) => !item.templatesOnly || hasExperimentTemplatesAccess)
                    .map((item) => {
                      const active = item.path === '/experiments'
                        ? (
                            location.pathname === '/experiments'
                            || (
                              location.pathname.startsWith('/experiments/')
                              && !location.pathname.startsWith('/experiments/templates')
                              && !location.pathname.startsWith('/experiments/processes')
                            )
                          )
                        : location.pathname === item.path || location.pathname.startsWith(`${item.path}/`);
                      const tooltipText = item.tooltip || item.text;
                      const listItemButton = (
                        <ListItemButton
                          selected={active}
                          onClick={() => handleNavigation(item.path)}
                          sx={{
                            pl: collapsed ? 2 : 4,
                            justifyContent: collapsed ? 'center' : 'flex-start',
                            minHeight: 48,
                          }}
                          aria-label={tooltipText}
                          aria-current={active ? 'page' : undefined}
                        >
                          <ListItemIcon
                            sx={{
                              color: active ? 'primary.main' : 'inherit',
                              minWidth: collapsed ? 0 : 40,
                              justifyContent: 'center',
                            }}
                          >
                            {item.icon}
                          </ListItemIcon>
                          {!collapsed && <ListItemText primary={item.text} />}
                        </ListItemButton>
                      );
                      return (
                        <ListItem key={item.path} disablePadding>
                          {collapsed ? (
                            <Tooltip title={tooltipText} placement="right" arrow>
                              {listItemButton}
                            </Tooltip>
                          ) : (
                            <Tooltip title={tooltipText} placement="right" arrow>
                              {listItemButton}
                            </Tooltip>
                          )}
                        </ListItem>
                      );
                    })}
                </List>
              </AccordionDetails>
            </Accordion>
          </>
        )}

        {/* Lab Mgmt Section */}
        {hasLabMgmtAccess && (
          <>
            <Divider sx={{ my: 1 }} />
            <Accordion
              expanded={labMgmtExpanded}
              onChange={(_, expanded) => setLabMgmtExpanded(expanded)}
              sx={{
                boxShadow: 'none',
                '&:before': { display: 'none' },
                '&.Mui-expanded': { margin: 0 },
              }}
            >
              <AccordionSummary
                expandIcon={!collapsed ? <ExpandMore /> : null}
                aria-label="Lab Management section"
                aria-controls="lab-mgmt-navigation-content"
                sx={{
                  px: 2,
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  '& .MuiAccordionSummary-content': {
                    my: 0,
                    justifyContent: collapsed ? 'center' : 'flex-start',
                  },
                }}
              >
                <ListItemIcon sx={{ minWidth: collapsed ? 0 : 40, justifyContent: 'center' }}>
                  {collapsed ? (
                    <Tooltip title="Lab Management" placement="right" arrow>
                      <SettingsApplicationsIcon
                        color={isLabMgmtRoute(location.pathname) ? 'primary' : 'inherit'}
                      />
                    </Tooltip>
                  ) : (
                    <SettingsApplicationsIcon
                      color={isLabMgmtRoute(location.pathname) ? 'primary' : 'inherit'}
                    />
                  )}
                </ListItemIcon>
                {!collapsed && (
                  <Tooltip title="Lab Management" placement="right" arrow>
                    <Typography variant="body1" sx={{ fontWeight: 600 }}>
                      Lab Mgmt
                    </Typography>
                  </Tooltip>
                )}
              </AccordionSummary>
              <AccordionDetails sx={{ p: 0 }}>
                <List component="nav" aria-label="lab management navigation">
                  {labMgmtItems
                    .filter((item) => !item.permission || hasPermission(item.permission))
                    .map((item) => {
                      const active = isActive(item.path, item.exact);
                      const displayText = item.text;
                      const tooltipText = item.tooltip || item.text;
                      const ariaLabelText = item.ariaLabel || `Navigate to ${item.text}`;
                      const listItemButton = (
                        <ListItemButton
                          selected={active}
                          onClick={() => handleNavigation(item.path)}
                          sx={{ 
                            pl: collapsed ? 2 : 4,
                            justifyContent: collapsed ? 'center' : 'flex-start',
                            minHeight: 48,
                          }}
                          aria-label={ariaLabelText}
                          aria-current={active ? 'page' : undefined}
                        >
                          <ListItemIcon
                            sx={{
                              color: active ? 'primary.main' : 'inherit',
                              minWidth: collapsed ? 0 : 40,
                              justifyContent: 'center',
                            }}
                          >
                            {item.icon}
                          </ListItemIcon>
                          {!collapsed && <ListItemText primary={displayText} />}
                        </ListItemButton>
                      );
                      
                      return (
                        <ListItem key={item.path} disablePadding>
                          {collapsed ? (
                            <Tooltip title={tooltipText} placement="right" arrow>
                              {listItemButton}
                            </Tooltip>
                          ) : item.tooltip ? (
                            <Tooltip title={tooltipText} placement="right" arrow>
                              {listItemButton}
                            </Tooltip>
                          ) : (
                            listItemButton
                          )}
                        </ListItem>
                      );
                    })}
                </List>
              </AccordionDetails>
            </Accordion>
          </>
        )}

        {/* Admin Section */}
        {hasAdminAccess && (
          <>
            <Divider sx={{ my: 1 }} />
            <Accordion
              expanded={adminExpanded}
              onChange={(_, expanded) => setAdminExpanded(expanded)}
              sx={{
                boxShadow: 'none',
                '&:before': { display: 'none' },
                '&.Mui-expanded': { margin: 0 },
              }}
            >
              <AccordionSummary
                expandIcon={!collapsed ? <ExpandMore /> : null}
                aria-label="Admin section"
                aria-controls="admin-navigation-content"
                sx={{
                  px: 2,
                  justifyContent: collapsed ? 'center' : 'flex-start',
                  '& .MuiAccordionSummary-content': {
                    my: 0,
                    justifyContent: collapsed ? 'center' : 'flex-start',
                  },
                }}
              >
                <ListItemIcon sx={{ minWidth: collapsed ? 0 : 40, justifyContent: 'center' }}>
                  <SettingsIcon
                    color={location.pathname.startsWith('/admin') ? 'primary' : 'inherit'}
                  />
                </ListItemIcon>
                {!collapsed && (
                  <Typography variant="body1" sx={{ fontWeight: 600 }}>
                    Admin
                  </Typography>
                )}
              </AccordionSummary>
              <AccordionDetails sx={{ p: 0 }}>
                <List component="nav" aria-label="admin navigation">
                  {adminItems.map((item) => {
                    const active = isActive(item.path, item.exact);
                    const listItemButton = (
                      <ListItemButton
                        selected={active}
                        onClick={() => handleNavigation(item.path)}
                        sx={{ 
                          pl: collapsed ? 2 : 4,
                          justifyContent: collapsed ? 'center' : 'flex-start',
                          minHeight: 48,
                        }}
                        aria-label={`Navigate to ${item.text}`}
                        aria-current={active ? 'page' : undefined}
                      >
                        <ListItemIcon
                          sx={{
                            color: active ? 'primary.main' : 'inherit',
                            minWidth: collapsed ? 0 : 40,
                            justifyContent: 'center',
                          }}
                        >
                          {item.icon}
                        </ListItemIcon>
                        {!collapsed && <ListItemText primary={item.text} />}
                      </ListItemButton>
                    );
                    
                    return (
                      <ListItem key={item.path} disablePadding>
                        {collapsed ? (
                          <Tooltip title={item.text} placement="right" arrow>
                            {listItemButton}
                          </Tooltip>
                        ) : (
                          listItemButton
                        )}
                      </ListItem>
                    );
                  })}
                </List>
              </AccordionDetails>
            </Accordion>
          </>
        )}
      </List>

      <Divider />

      {/* User Info Section */}
      {!collapsed && (
        <Box sx={{ p: 2 }}>
          <Typography
            variant="body2"
            sx={{ color: 'text.secondary', fontWeight: 500 }}
          >
            {user?.username} ({user?.role})
          </Typography>
        </Box>
      )}
    </Box>
  );

  return (
    <Box
      component="nav"
      sx={{
        width: { sm: collapsed ? DRAWER_WIDTH_COLLAPSED : DRAWER_WIDTH },
        flexShrink: { sm: 0 },
        transition: theme.transitions.create('width', {
          easing: theme.transitions.easing.sharp,
          duration: theme.transitions.duration.enteringScreen,
        }),
      }}
      aria-label="main navigation"
    >
      {/* Mobile drawer */}
      <Drawer
        variant="temporary"
        open={mobileOpen}
        onClose={onMobileClose}
        ModalProps={{
          keepMounted: true, // Better open performance on mobile
        }}
        sx={{
          display: { xs: 'block', sm: 'none' },
          '& .MuiDrawer-paper': {
            boxSizing: 'border-box',
            width: DRAWER_WIDTH,
          },
        }}
      >
        {drawerContent}
      </Drawer>

      {/* Desktop drawer */}
      <Drawer
        variant="permanent"
        sx={{
          display: { xs: 'none', sm: 'block' },
          '& .MuiDrawer-paper': {
            boxSizing: 'border-box',
            width: collapsed ? DRAWER_WIDTH_COLLAPSED : DRAWER_WIDTH,
            overflowX: 'hidden',
            transition: theme.transitions.create('width', {
              easing: theme.transitions.easing.sharp,
              duration: theme.transitions.duration.enteringScreen,
            }),
          },
        }}
        open
      >
        {drawerContent}
      </Drawer>
    </Box>
  );
};

export default Sidebar;
