/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Backend base URL; defaults to the local FastAPI server. */
  readonly VITE_API_BASE?: string;
  /** Dev only: access token when the UI runs in a plain browser (no Electron). */
  readonly VITE_API_TOKEN?: string;
}

interface Window {
  /** Provided by preload.js inside Electron; absent in a plain browser. */
  butler?: {
    getToken: () => Promise<string>;
    pickFolder: () => Promise<string | null>;
    openPet: () => Promise<boolean>;
    closePet: () => Promise<boolean>;
    isPetOpen: () => Promise<boolean>;
    onPetState: (callback: (open: boolean) => void) => () => void;
  };
}
