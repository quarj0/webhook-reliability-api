"use client";

import { ToastBar, Toaster } from "react-hot-toast";

export function ToastProvider() {
  return (
    <Toaster
      position="top-center"
      containerStyle={{ top: "calc(env(safe-area-inset-top, 0px) + 16px)" }}
      reverseOrder={false}
      gutter={10}
      toastOptions={{
        duration: 4000,
        style: {
          maxWidth: "min(420px, calc(100vw - 32px))",
          background: "#172532",
          color: "#fff",
          borderRadius: "10px",
          fontSize: "13px",
          padding: "12px 16px",
        },
        success: { duration: 3500 },
        error: { duration: 6000 },
      }}
    >
      {(t) => (
        <ToastBar toast={t}>
          {({ icon, message }) => (
            <div
              className={t.type === "error" ? "form-error" : ""}
              role={t.type === "error" ? "alert" : undefined}
              style={{
                display: "flex",
                alignItems: "center",
                gap: "8px",
                margin: 0,
                padding: 0,
                background: "transparent",
                border: 0,
                color: "inherit",
                fontSize: "inherit",
              }}
            >
              {icon}
              {message}
            </div>
          )}
        </ToastBar>
      )}
    </Toaster>
  );
}
