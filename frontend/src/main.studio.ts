import { createApp } from 'vue'
import { createPinia } from 'pinia'
import StudioApp from '@/views/studio/StudioApp.vue'
import '@/styles/studio.css'

createApp(StudioApp).use(createPinia()).mount('#app')
