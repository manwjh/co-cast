import { createApp } from 'vue'
import { createPinia } from 'pinia'
import ConsoleApp from '@/views/console/ConsoleApp.vue'
import '@/style.css'

createApp(ConsoleApp).use(createPinia()).mount('#app')
