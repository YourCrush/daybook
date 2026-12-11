import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from "react";
import { Button } from "./ui";

interface ConfirmOptions {
  title: string;
  body?: ReactNode;
  confirmLabel: string;
  danger?: boolean;
}

interface ToastMsg {
  id: number;
  text: string;
  action?: { label: string; run: () => void };
}

interface Ctx {
  confirm: (opts: ConfirmOptions) => Promise<boolean>;
  toast: (text: string, action?: ToastMsg["action"]) => void;
}

const DialogContext = createContext<Ctx>({ confirm: async () => false, toast: () => {} });

export function useDialogs() {
  return useContext(DialogContext);
}

export function DialogProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<(ConfirmOptions & { resolve: (ok: boolean) => void }) | null>(null);
  const [toasts, setToasts] = useState<ToastMsg[]>([]);
  const dialogRef = useRef<HTMLDialogElement>(null);

  const confirm = useCallback(
    (opts: ConfirmOptions) => new Promise<boolean>((resolve) => setPending({ ...opts, resolve })),
    [],
  );
  const toast = useCallback((text: string, action?: ToastMsg["action"]) => {
    const id = Date.now() + Math.random();
    setToasts((t) => [...t, { id, text, action }]);
    window.setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), 8000);
  }, []);

  useEffect(() => {
    if (pending) dialogRef.current?.showModal();
    else dialogRef.current?.close();
  }, [pending]);

  const close = (ok: boolean) => {
    pending?.resolve(ok);
    setPending(null);
  };

  return (
    <DialogContext.Provider value={{ confirm, toast }}>
      {children}
      <dialog
        ref={dialogRef}
        onCancel={(e) => {
          e.preventDefault();
          close(false);
        }}
        className="m-auto w-[440px] max-w-[calc(100vw-32px)] rounded-[18px] border-0 bg-panel p-0 text-ink shadow-[0_20px_60px_rgba(24,36,43,0.25)] backdrop:bg-[rgba(24,36,43,0.35)]"
      >
        {pending && (
          <div className="flex flex-col gap-3 p-6">
            <h2 className="m-0 text-lg font-semibold">{pending.title}</h2>
            {pending.body && <div className="text-[15px] leading-relaxed text-body">{pending.body}</div>}
            <div className="mt-3 flex justify-end gap-2.5">
              <Button onClick={() => close(false)}>Cancel</Button>
              <Button variant={pending.danger ? "danger" : "primary"} onClick={() => close(true)}>
                {pending.confirmLabel}
              </Button>
            </div>
          </div>
        )}
      </dialog>
      <div className="pointer-events-none fixed bottom-6 left-1/2 z-50 flex -translate-x-1/2 flex-col items-center gap-2" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div key={t.id} className="pointer-events-auto flex items-center gap-4 rounded-full bg-ink px-5 py-2.5 text-sm text-white shadow-lg">
            <span>{t.text}</span>
            {t.action && (
              <button
                type="button"
                className="cursor-pointer border-0 bg-transparent font-semibold text-[#AFC0FF] hover:text-white"
                onClick={() => {
                  t.action!.run();
                  setToasts((all) => all.filter((x) => x.id !== t.id));
                }}
              >
                {t.action.label}
              </button>
            )}
          </div>
        ))}
      </div>
    </DialogContext.Provider>
  );
}
