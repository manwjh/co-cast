import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ObserveApp from '@/views/observe/ObserveApp.vue'
import '@/style.css'

createApp(ObserveApp).use(createPinia()).mount('#app')
