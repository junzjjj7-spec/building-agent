import { createRouter, createWebHistory } from 'vue-router'
import ImportDocumentView from '../views/ImportDocumentView.vue'
import CanonicalEditorView from '../views/CanonicalEditorView.vue'
import QuestionnaireView from '../views/QuestionnaireView.vue'
import ScoreReportView from '../views/ScoreReportView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', redirect: '/import' },
    { path: '/import', name: 'import', component: ImportDocumentView },
    { path: '/canonical', name: 'canonical', component: CanonicalEditorView },
    { path: '/questionnaire', name: 'questionnaire', component: QuestionnaireView },
    { path: '/score', name: 'score', component: ScoreReportView },
  ],
})

export default router
