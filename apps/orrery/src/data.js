// What the world shows. Written by hand from the repo, so check it against
// these when a machine or service changes:
//   infra/stacks/{lab,edge,qnta}/machines.auto.tfvars   machines, nodes, services
//   docs/gitops/naming.md                               why each name
//   docs/gitops/services.md                             services and ports
//   docs/gitops/{ingress,backups,observability,singularity}.md   the flows

export const CATS = {
  observe: { label: 'observability', color: '#5fd4ff' },
  platform: { label: 'lab tooling', color: '#d7dcea' },
  app: { label: 'apps', color: '#ff9bd0' },
  media: { label: 'media', color: '#7dffa8' },
  agent: { label: 'agents', color: '#b79bff' },
  ingress: { label: 'ingress', color: '#ff7ad9' },
  storage: { label: 'storage', color: '#ffc46b' },
};

const s = (name, cat, port, note) => ({ name, cat, port, note });

// Each node is a star. Its VMs orbit it.
export const SYSTEMS = [
  {
    id: 'xps-pve',
    kind: 'Proxmox node · stack lab',
    blurb: 'The first node, a laptop. Runs the provider’s own machines.',
    color: '#ffb066',
    hot: '#fff1d6',
    angle: 90,
    radius: 4.2,
    vms: [
      {
        id: 'jwst',
        model: 'telescope',
        role: 'Observability and the lab’s own tooling',
        why: 'The James Webb telescope sees infrared, so it sees through the dust that blocks optical instruments.',
        facts: ['vm 101', 'stack lab'],
        orbit: 14,
        services: [
          s('grafana', 'observe', null, 'dashboards and alerts'),
          s('prometheus', 'observe', null, 'metrics'),
          s('loki', 'observe', null, 'logs'),
          s('tempo', 'observe', null, 'traces'),
          s('home', 'observe', null, 'the lab’s front page'),
          s('dockhand', 'platform', 9000, 'operating containers'),
          s('registry', 'platform', 5000, 'images CI builds'),
          s('registry-ui', 'platform', 8082),
          s('diun', 'platform', null, 'says when a pinned image has a newer tag'),
          s('dash', 'platform'),
          s('immich-share', 'app', null, 'public photo share links'),
          s('qr', 'app', 8097, 'QR codes that can change after printing'),
          s('paradigm-tunnel', 'ingress'),
          s('rustdesk', 'platform', 21116, 'remote desktop'),
          s('cosmos', 'app', 8105, 'the owner’s personal hub'),
          s('hermes', 'agent', 8106, 'the owner’s agent on WhatsApp'),
          s('novaflix', 'app', 8108, 'what a few friends watch'),
          s('novaflix-admin', 'app', 8109),
          s('hindsight', 'agent', 8119, 'shared memory for agents'),
        ],
      },
      {
        id: 'ark',
        model: 'ark',
        role: 'Backup server',
        why: 'It carries everything through the flood. What is on it is what survives.',
        facts: ['vm 104', 'stack lab', 'Proxmox Backup Server'],
        orbit: 21,
        services: [s('pbs', 'storage', 8007, 'nightly, encrypted on the node')],
      },
      {
        id: 'horizon',
        model: 'gate',
        role: 'Ingress: where the outside meets the lab',
        why: 'A boundary. Who may enter is decided here, not at Cloudflare.',
        facts: ['vm 105', 'stack lab'],
        orbit: 28,
        services: [
          s('cloudflared', 'ingress', null, 'the tunnel'),
          s('traefik', 'ingress', 443, 'routes and certificates'),
          s('pocket-id', 'ingress', null, 'passkey sign-in'),
        ],
      },
    ],
  },
  {
    id: 'zima-pve',
    kind: 'Proxmox node · stack edge',
    blurb: 'A ZimaBoard 2, wired. Runs what people use at home.',
    color: '#7fb8ff',
    hot: '#eaf4ff',
    angle: 210,
    radius: 3.4,
    vms: [
      {
        id: 'magnetosphere',
        model: 'magnetosphere',
        role: 'DNS with ad blocking for every device at home',
        why: 'The magnetosphere turns the solar wind aside before it reaches the ground, as this turns ads aside before they reach a device.',
        facts: ['vm 301', 'stack edge'],
        orbit: 12,
        services: [s('pi-hole', 'ingress', 53, 'logs each lookup per device')],
      },
      {
        id: 'nebula',
        model: 'nebula',
        role: 'Where the apps run',
        why: 'A nebula is where stars form. The apps people use live here.',
        facts: ['vm 302', 'stack edge'],
        orbit: 19,
        services: [
          s('adventurelog', 'app', 8098, 'travel log, photos from Immich'),
          s('forgejo', 'app', 8100, 'the lab’s git host'),
          s('karakeep', 'app', 8107, 'bookmarks that tag themselves'),
          s('sure', 'app', 8104, 'personal finance'),
        ],
      },
      {
        id: 'aurora',
        model: 'aurora',
        role: 'Films and shows',
        why: 'The show in the sky that people look up and watch.',
        facts: ['vm 303', 'stack edge', 'iGPU passed through'],
        orbit: 26,
        services: [
          s('jellyfin', 'media', 8110, 'plays the library on the NAS'),
          s('jellyfin-public', 'ingress', 443, 'the door for friends'),
          s('seerr', 'media', 8118, 'browse and request'),
          s('sonarr', 'media', 8112, 'shows'),
          s('radarr', 'media', 8113, 'films'),
          s('lidarr', 'media', 8117, 'music'),
          s('prowlarr', 'media', 8111, 'indexers'),
          s('bazarr', 'media', 8114, 'subtitles'),
          s('sabnzbd', 'media', 8115, 'Usenet'),
          s('qbittorrent', 'media', 8116, 'torrents, out through Mullvad'),
          s('recyclarr', 'media', null, 'quality profiles, daily'),
        ],
      },
    ],
  },
  {
    id: 'pve',
    kind: 'Proxmox node · stack qnta',
    blurb: 'The second node. Carries the first tenant, qnta, on a tailnet of its own.',
    color: '#c79bff',
    hot: '#f3e9ff',
    angle: 330,
    radius: 3.8,
    tenant: 'qnta',
    // Interchangeable members share an orbit, as numbered machines share a name.
    vms: [
      ['qnta-mgmt', 201, 'Swarm manager: registry and the management services'],
      ['qnta-test', 207, 'Swarm worker: test, where development deploys'],
      ['qnta-prod', 208, 'Swarm worker: prod'],
      ['qnta-network', 205, 'The tenant’s horizon: tunnel, reverse proxy, sign-in'],
      ['qnta-observability', 206, 'The tenant’s jwst: metrics, logs, dashboards and alerts'],
    ].map(([id, vm, role]) => ({
      id,
      model: 'crystal',
      role,
      why: 'Named for its owner and its job. The tenant owns everything from the VM up.',
      facts: [`vm ${vm}`, 'stack qnta', 'tenant tailnet'],
      orbit: 18,
      services: [],
    })),
  },
];

export const SINGULARITY = {
  id: 'singularity',
  kind: 'NAS',
  role: 'Storage',
  why: 'Everything collapses inward. It is where the data goes.',
  facts: ['a physical appliance, not a VM', 'backups, media, photos, app data'],
  services: [
    s('immich', 'app', null, 'the photo library'),
    s('photo-jobs', 'app', null, 'sorts and routes photos'),
    s('alloy', 'observe', null, 'its telemetry'),
  ],
};

// Things outside the lab that the lab talks to.
export const OUTSIDE = [
  {
    id: 'quasar',
    model: 'quasar',
    kind: 'workstation',
    role: 'WSL on the desktop',
    why: 'The brightest thing in the sky while it is on, and off the rest of the time.',
    facts: ['in the lab only while the desktop is on'],
    pos: [150, 62, -96],
    view: 120,
  },
  {
    id: 'cloudflare',
    model: 'edge',
    kind: 'public edge',
    role: 'The tunnel from the internet',
    why: 'Only three names are public: auth, share and qr. Everything else needs the tailnet.',
    facts: ['routes and records are diffs in the cloudflare stack'],
    pos: [-30, 58, 168],
    view: 34,
  },
  {
    id: 'github',
    model: 'station',
    kind: 'mission control',
    role: 'GitHub Actions',
    why: 'main is production. A merge can deploy; the runner reaches the lab over the tailnet.',
    facts: ['plan, apply, Ansible Builder, Proxmox Node'],
    pos: [26, 74, -168],
    view: 30,
  },
];

export const FLOW_TYPES = {
  telemetry: { label: 'telemetry', color: '#5fd4ff', hint: 'Alloy on every host, to Prometheus and Loki' },
  backup: { label: 'backups', color: '#ffc46b', hint: 'vzdump to ark, ark’s datastore on the NAS' },
  ingress: { label: 'ingress', color: '#ff7ad9', hint: 'tunnel and tailnet, through horizon' },
  storage: { label: 'storage', color: '#c9b8ff', hint: 'NFS mounts on the NAS' },
  deploy: { label: 'deploys', color: '#7dffa8', hint: 'GitHub Actions over the tailnet' },
};

// [from, to, type]
export const FLOWS = [
  ['ark', 'jwst', 'telemetry'],
  ['horizon', 'jwst', 'telemetry'],
  ['xps-pve', 'jwst', 'telemetry'],
  ['magnetosphere', 'jwst', 'telemetry'],
  ['nebula', 'jwst', 'telemetry'],
  ['aurora', 'jwst', 'telemetry'],
  ['singularity', 'jwst', 'telemetry'],
  ['qnta-mgmt', 'qnta-observability', 'telemetry'],
  ['qnta-test', 'qnta-observability', 'telemetry'],
  ['qnta-prod', 'qnta-observability', 'telemetry'],
  ['qnta-network', 'qnta-observability', 'telemetry'],

  ['xps-pve', 'ark', 'backup'],
  ['ark', 'singularity', 'backup'],

  ['cloudflare', 'horizon', 'ingress'],
  ['horizon', 'jwst', 'ingress'],
  ['horizon', 'nebula', 'ingress'],
  ['horizon', 'aurora', 'ingress'],

  ['aurora', 'singularity', 'storage'],
  ['nebula', 'singularity', 'storage'],

  ['github', 'xps-pve', 'deploy'],
  ['github', 'zima-pve', 'deploy'],
  ['github', 'pve', 'deploy'],
  ['github', 'singularity', 'deploy'],
  ['quasar', 'github', 'deploy'],
];
