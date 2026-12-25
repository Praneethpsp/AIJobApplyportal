import {
  LayoutDashboard,
  Compass,
  CheckCircle2,
  FilterX,
  Kanban,
  FileEdit,
  GraduationCap,
  Settings2,
} from 'lucide-react';

export const NAV_GROUPS = [
  {
    id: 'workspace',
    label: 'Workspace',
    items: [
      {
        id: 'dashboard',
        label: 'Overview',
        pageTitle: 'Overview',
        pageSubtitle: 'Pipeline health, top matches, and next steps',
        icon: LayoutDashboard,
      },
      {
        id: 'discovery',
        label: 'Discover',
        pageTitle: 'Discover Jobs',
        pageSubtitle: 'Configure target criteria, sources, and live scans',
        icon: Compass,
      },
      {
        id: 'matches',
        label: 'Matches',
        pageTitle: 'Eligible Matches',
        pageSubtitle: 'Roles that passed your skill, experience, and CTC checks',
        icon: CheckCircle2,
        badgeKey: 'eligible',
        badgeTone: 'success',
      },
      {
        id: 'ignored',
        label: 'Filtered Out',
        pageTitle: 'Filtered Out',
        pageSubtitle: 'Jobs excluded automatically with clear gate reasons',
        icon: FilterX,
        badgeKey: 'ignored',
        badgeTone: 'muted',
      },
      {
        id: 'tracker',
        label: 'Tracker',
        pageTitle: 'Application Tracker',
        pageSubtitle: 'Manage pipeline stages, follow-ups, and recruiter notes',
        icon: Kanban,
        badgeKey: 'overdue',
        badgeTone: 'danger',
      },
    ],
  },
  {
    id: 'tools',
    label: 'Career Tools',
    items: [
      {
        id: 'tailoring',
        label: 'Tailoring',
        pageTitle: 'Resume Tailoring',
        pageSubtitle: 'Evidence-based resume variants, cover letters, and outreach',
        icon: FileEdit,
      },
      {
        id: 'upskill',
        label: 'Upskill',
        pageTitle: 'Skill Gap Studio',
        pageSubtitle: 'Market demand heatmap and targeted 4-week study roadmap',
        icon: GraduationCap,
      },
      {
        id: 'settings',
        label: 'Settings',
        pageTitle: 'Settings',
        pageSubtitle: 'Automation schedule, job source adapters, and matching rules',
        icon: Settings2,
      },
    ],
  },
];

export const ALL_NAV_ITEMS = NAV_GROUPS.flatMap((group) => group.items);

export const VALID_TAB_IDS = new Set(ALL_NAV_ITEMS.map((item) => item.id));

export const MOBILE_QUICK_TABS = ['dashboard', 'discovery', 'matches', 'tracker'];

export function getNavItem(tabId) {
  return ALL_NAV_ITEMS.find((item) => item.id === tabId) || ALL_NAV_ITEMS[0];
}
