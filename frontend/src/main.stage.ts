import { createApp } from 'vue'
import { createPinia } from 'pinia'
import StageApp from '@/views/stage/StageApp.vue'
import '@/styles/stage.css'

createApp(StageApp).use(createPinia()).mount('#app')
