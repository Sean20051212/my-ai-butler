/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Backend base URL; defaults to the local FastAPI server. */
  readonly VITE_API_BASE?: string;
}

interface Window {
  /** Provided by preload.js inside Electron; absent in a plain browser. */
  butler?: {
    openPet: () => Promise<boolean>;
    closePet: () => Promise<boolean>;
    isPetOpen: () => Promise<boolean>;
    onPetState: (callback: (open: boolean) => void) => () => void;
  };
}
