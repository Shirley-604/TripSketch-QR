import { createApp } from 'vue'
import { createRouter, createWebHistory } from 'vue-router'
import {
  Affix,
  Alert,
  BackTop,
  Button,
  Card,
  Checkbox,
  Col,
  Collapse,
  DatePicker,
  Descriptions,
  Divider,
  Dropdown,
  Empty,
  Form,
  Input,
  Layout,
  List,
  Menu,
  Modal,
  Progress,
  Radio,
  Row,
  Select,
  Space,
  Tag,
} from 'ant-design-vue'
import 'ant-design-vue/dist/reset.css'
import './styles/handdrawn.css'
import App from './App.vue'

const Home = () => import('./views/Home.vue')
const Result = () => import('./views/Result.vue')
const Recommendation = () => import('./views/Recommendation.vue')

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: "/connect/xiaohongshu", component: () => import("./views/XiaohongshuConnect.vue") },
    {
      path: '/',
      name: 'Home',
      component: Home
    },
    {
      path: '/result',
      name: 'Result',
      component: Result
    },
    {
      path: '/recommendations',
      name: 'Recommendation',
      component: Recommendation
    },
    {
      path: '/:pathMatch(.*)*',
      name: 'NotFound',
      component: () => import('./views/NotFound.vue')
    }
  ]
})

const app = createApp(App)
const antComponents = [
  Affix,
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Collapse,
  DatePicker,
  Descriptions,
  Divider,
  Dropdown,
  Empty,
  Form,
  Input,
  Layout,
  List,
  Menu,
  Modal,
  Progress,
  Radio,
  Row,
  Select,
  Space,
  Tag,
]

app.use(router)
antComponents.forEach((component: any) => {
  app.use(component)
})
// BackTop 在 ant-design-vue 4.x 中没有 install 方法，需用 app.component 直接注册。
app.component('ABackTop', BackTop)

app.mount('#app')
