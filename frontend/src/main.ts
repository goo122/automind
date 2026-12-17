import { ElLoading } from "element-plus";
import "element-plus/theme-chalk/base.css";
import "element-plus/es/components/loading/style/css";
import "element-plus/es/components/message/style/css";
import "element-plus/es/components/message-box/style/css";
import { createPinia } from "pinia";
import { createApp } from "vue";

import App from "./App.vue";
import router from "./router";
import "./styles/tokens.css";
import "./styles/main.css";

window.addEventListener("error", (event) => {
  const msg = event.message || "";
  if (
    msg.includes("ResizeObserver loop completed with undelivered notifications") ||
    msg.includes("ResizeObserver loop limit exceeded")
  ) {
    event.stopImmediatePropagation();
  }
});

const app = createApp(App);
app.use(createPinia());
app.use(router);
app.use(ElLoading);
app.mount("#app");
