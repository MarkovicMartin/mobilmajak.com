/**
 * Jediný zdroj pravdy pro hlavní navigaci (sidebar, drawer, Clarity).
 */
import { getNavChildren, PARENTS_WITH_CHILDREN } from './navChildren';
import { getAnalyticsSection } from '../modules/analytics/analyticsSections';
import { plansIdFromPath, PLANS_SECTIONS } from '../modules/plans/plansSections';
import { TASKS_SECTIONS } from '../modules/tasks/tasksSections';
import { FINANCE_MODULE_ENABLED, DAILY_DUTIES_MODULE_ENABLED } from './featureFlags';

export const NAV_GROUPS = [
    {
        id: 'overview',
        label: 'Přehled',
        items: [
            { sectionKey: 'main', label: 'Domů', path: '/', icon: 'fa-home' },
        ],
    },
    {
        id: 'content',
        label: 'Obsah',
        items: [
            { sectionKey: 'news', label: 'Novinky', path: '/news', icon: 'fa-newspaper' },
        ],
    },
    {
        id: 'commerce',
        label: 'Obchod',
        items: [
            { sectionKey: 'analytics', label: 'Analytika', path: '/analytics', adminOnly: true, icon: 'fa-chart-bar' },
            { sectionKey: 'plans', label: 'Plány', path: '/plans', adminOnly: true, icon: 'fa-tasks' },
            ...(FINANCE_MODULE_ENABLED
                ? [
                    { sectionKey: 'finance', label: 'Finance', path: '/finance', icon: 'fa-coins' },
                ]
                : []),
            { sectionKey: 'orders', label: 'Objednávky', path: '/orders', icon: 'fa-shopping-cart' },
            { sectionKey: 'reklamace', label: 'Reklamace', path: '/reklamace', icon: 'fa-undo-alt' },
            { sectionKey: 'wreck-parts', label: 'Díly z vraků', path: '/wreck-parts', icon: 'fa-mobile-alt' },
            { sectionKey: 'kategorie-zbozi', label: 'Kategorie zboží', path: '/kategorie-zbozi', icon: 'fa-tags' },
            { sectionKey: 'leaderboard', label: 'Žebříček', path: '/leaderboard', icon: 'fa-trophy' },
        ],
    },
    {
        id: 'operations',
        label: 'Operativa',
        items: [
            { sectionKey: 'shifts', label: 'Směny', path: '/shifts', icon: 'fa-calendar-alt' },
            { sectionKey: 'tasks', label: 'Úkoly', path: '/tasks', icon: 'fa-clipboard-list' },
            { sectionKey: 'coaching', label: 'Výkony', path: '/coaching', icon: 'fa-user-check' },
        ],
    },
    {
        id: 'tools',
        label: 'Nástroje',
        items: [
            { sectionKey: 'access', label: 'Přístupy', path: '/access', icon: 'fa-key' },
            { sectionKey: 'knowledge', label: 'Znalostní báze', path: '/knowledge', icon: 'fa-book' },
            ...(DAILY_DUTIES_MODULE_ENABLED
                ? [{ sectionKey: 'daily-duties', label: 'Denní povinnosti', path: '/daily-duties', icon: 'fa-clipboard-check' }]
                : []),
            { sectionKey: 'tickets', label: 'Tickety', path: '/my-tickets', icon: 'fa-ticket-alt' },
        ],
    },
];

export const ADMIN_NAV_GROUP = {
    id: 'admin',
    label: 'Správa',
    adminOnly: true,
    items: [
        { sectionKey: 'users', label: 'Uživatelé', path: '/users', adminOnly: true, icon: 'fa-users' },
        { sectionKey: 'categories', label: 'Kategorie', path: '/categories', adminOnly: true, icon: 'fa-tags' },
        { sectionKey: 'stores', label: 'Prodejny', path: '/stores', adminOnly: true, icon: 'fa-store' },
    ],
};

/** Plochý seznam pro zpětnou kompatibilitu (DockNavbar, testy). */
export const NAV_ITEMS = NAV_GROUPS.flatMap((g) => g.items);

export const ALL_NAV_ITEMS = [
    ...NAV_ITEMS,
    ...ADMIN_NAV_GROUP.items,
];

export const isNavActive = (path, locationPath) => {
    if (path === '/') return locationPath === '/';
    if (path === '/coaching') {
        return locationPath === '/coaching' || locationPath.startsWith('/coaching/');
    }
    if (path === '/analytics') {
        return locationPath === '/analytics' || locationPath.startsWith('/analytics/');
    }
    if (path === '/finance') {
        return locationPath === '/finance' || locationPath.startsWith('/finance/');
    }
    return locationPath === path || locationPath.startsWith(`${path}/`);
};

export const isNavItemVisible = (item, { isAdmin, canManageTasks, canAccessCoaching }) => {
    if (item.adminOnly && !isAdmin()) return false;
    if (item.managerOnly && !canManageTasks()) return false;
    if (item.coachingOnly && !canAccessCoaching()) return false;
    return true;
};

/** Prodejce otevře rovnou analýzu výkonu. Vedoucí a admin zůstanou na přehledu týmu. */
const resolveNavItem = (item, auth) => {
    if (item.sectionKey === 'coaching' && !auth.canAccessCoaching()) {
        return { ...item, path: '/coaching/compare' };
    }
    return item;
};

const attachChildren = (item, auth) => {
    if (!PARENTS_WITH_CHILDREN.has(item.sectionKey)) {
        return { ...item, children: [] };
    }
    const children = isNavItemVisible(item, auth) ? getNavChildren(item, auth) : [];
    return { ...item, children };
};

const flattenItemsForMobile = (items, auth) =>
    items.flatMap((item) => {
        if (!isNavItemVisible(item, auth)) return [];
        const children = getNavChildren(item, auth);
        if (children.length > 0) return children;
        return [item];
    });

export const getVisibleNavGroups = (auth, { mobile = false } = {}) => {
    const groups = NAV_GROUPS.map((group) => {
        const visible = group.items
            .filter((item) => isNavItemVisible(item, auth))
            .map((item) => resolveNavItem(item, auth));
        const items = mobile
            ? flattenItemsForMobile(visible, auth)
            : visible.map((item) => attachChildren(item, auth));
        return { ...group, items };
    }).filter((group) => group.items.length > 0);

    if (auth.isAdmin() && ADMIN_NAV_GROUP.items.length > 0) {
        groups.push({
            ...ADMIN_NAV_GROUP,
            items: ADMIN_NAV_GROUP.items.filter((item) => isNavItemVisible(item, auth)),
        });
    }

    return groups;
};

/** Položky profilu pro mobilní drawer (místo záložek v modulu). */
export const getProfileNavChildren = (auth) => getNavChildren({ sectionKey: 'profile' }, auth);

export const getRouteLabel = (pathname) => {
    if (!pathname || pathname === '/') {
        return ALL_NAV_ITEMS.find((i) => i.path === '/')?.label || 'Domů';
    }
    if (pathname.startsWith('/analytics/')) {
        const id = pathname.replace('/analytics/', '').split('/')[0];
        return getAnalyticsSection(id)?.tabLabel || 'Analytika';
    }
    if (pathname.startsWith('/plans/')) {
        const section = PLANS_SECTIONS.find((s) => s.id === plansIdFromPath(pathname));
        return section?.tabLabel || 'Plány';
    }
    if (pathname.startsWith('/finance/platby')) {
        return 'Finance – Platby';
    }
    if (pathname.startsWith('/finance/ucetni')) {
        return 'Finance – Účetní';
    }
    if (pathname === '/finance' || pathname.startsWith('/finance/')) {
        return 'Finance – Faktury';
    }
    if (pathname.startsWith('/reklamace')) {
        return 'Reklamace';
    }
    if (pathname.startsWith('/wreck-parts')) {
        return 'Díly z vraků';
    }
    if (pathname.startsWith('/kategorie-zbozi/audit')) {
        return 'Kategorie zboží – Audit';
    }
    if (pathname.startsWith('/kategorie-zbozi/zakladani') || pathname.startsWith('/kategorie-zbozi/automatizace')) {
        return 'Kategorie zboží – Automatizace karet';
    }
    if (pathname.startsWith('/kategorie-zbozi')) {
        return 'Kategorie zboží';
    }
    if (pathname.startsWith('/knowledge')) {
        return 'Znalostní báze';
    }
    if (pathname.startsWith('/daily-duties')) {
        return 'Denní povinnosti';
    }
    if (pathname.startsWith('/tasks/')) {
        const section = TASKS_SECTIONS.find((s) => s.path === pathname.replace(/^\/tasks\/?/, '').split('/')[0]);
        return section ? `Úkoly – ${section.tabLabel}` : 'Úkoly';
    }
    if (pathname === '/tasks' || pathname === '/my-tasks') {
        return 'Úkoly';
    }
    if (pathname === '/vykon' || pathname.startsWith('/vykon/')) {
        return 'Výkony';
    }
    if (pathname.startsWith('/coaching')) {
        if (pathname.includes('/compare')) return 'Analýza výkonu';
        if (pathname.includes('/seller/')) return 'Výkony';
        return 'Přehled týmu';
    }
    const match = ALL_NAV_ITEMS.find((item) => isNavActive(item.path, pathname));
    return match?.label || pathname.replace(/^\//, '');
};

export const navigateNavItem = (navigate, item) => {
    if (item.navState) {
        navigate(item.path, { state: item.navState });
    } else {
        navigate(item.path);
    }
};

export const isNavItemLinkActive = (item, pathname, locationState) => {
    if (item.navState?.view) {
        const view = locationState?.view || 'calendar';
        return pathname === '/shifts' && view === item.navState.view;
    }
    if (item.navState?.profileTab) {
        const tab = locationState?.profileTab || 'calendar';
        return pathname === '/profile' && tab === item.navState.profileTab;
    }
    if (item.isChild && item.path) {
        return pathname === item.path || pathname.startsWith(`${item.path}/`);
    }
    return isNavActive(item.path, pathname);
};
