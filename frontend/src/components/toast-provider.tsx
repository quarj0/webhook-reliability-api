"use client";

import { Toaster } from "react-hot-toast";

export function ToastProvider() {
  return (
    <Toaster
      position="top-right"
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
    />
  );
}
