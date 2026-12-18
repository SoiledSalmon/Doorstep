// Edit this file to change links and names; nothing else needs touching.
export const site = {
  name: 'Doorstep',
  repo: 'https://github.com/SoiledSalmon/Doorstep',
  docs: {
    design: 'https://github.com/SoiledSalmon/Doorstep/blob/main/docs/specs/design.md',
    architecture: 'https://github.com/SoiledSalmon/Doorstep/blob/main/docs/architecture.md',
    handoff: 'https://github.com/SoiledSalmon/Doorstep/blob/main/docs/handoff.md',
    api: 'https://github.com/SoiledSalmon/Doorstep/blob/main/api/openapi.yaml',
    campus: 'https://github.com/SoiledSalmon/Doorstep/blob/main/docs/campus/rvce/README.md',
  },
  // Add people here and a "Built by" block appears in the footer. Left empty on purpose.
  team: [] as { name: string; role: string; url?: string }[],
};

export const SURFACES = [
  {
    href: '/console',
    title: 'Operations console',
    role: 'Staff · mapper, dispatcher, admin',
    description: 'Capture buildings and walks, approve structures, build route graphs, and dispatch teams.',
    cta: 'Open console',
  },
  {
    href: '/request',
    title: 'Resident request',
    role: 'Caller · no sign-in needed',
    description: 'Send a simulated emergency request with optional browser location and get a job code.',
    cta: 'Request help',
  },
  {
    href: '/responder',
    title: 'Responder link',
    role: 'Field · link or job code',
    description: 'Open a dispatch handoff link or job code to view the door photo and walking directions.',
    cta: 'Open responder',
  },
  {
    href: '/report',
    title: 'Report a problem',
    role: 'Public · location feedback',
    description: 'Flag a wrong building pin, demolished structure, or missing entrance for verification.',
    cta: 'Send a report',
  },
] as const;
