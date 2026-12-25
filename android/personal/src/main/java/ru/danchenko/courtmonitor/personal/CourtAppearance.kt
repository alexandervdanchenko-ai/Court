package ru.danchenko.courtmonitor.personal

import android.content.Context
import android.content.res.Configuration

/** Appearance is local UI preference only, never a pairing, license or case setting. */
internal enum class CourtAppearance(val title:String) {
    FLUENT_LIGHT("Светлая"), LEGACY_LIGHT("Прежняя светлая"),
    LEGACY_DARK("Прежняя тёмная"), LEGACY_SYSTEM("Прежняя по системе");
    fun isDark(context:Context)=this==LEGACY_DARK || (this==LEGACY_SYSTEM &&
        context.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK==Configuration.UI_MODE_NIGHT_YES)
    fun theme(context:Context)=when{
        this==FLUENT_LIGHT->R.style.Theme_CourtPersonal
        isDark(context)->R.style.Theme_CourtPersonal_LegacyDark
        else->R.style.Theme_CourtPersonal_LegacyLight
    }
    companion object {
        private const val PREFS="courtmonitor-appearance-v1"
        private const val KEY="mode"
        fun read(context:Context):CourtAppearance=runCatching{
            valueOf(context.getSharedPreferences(PREFS,Context.MODE_PRIVATE).getString(KEY,FLUENT_LIGHT.name).orEmpty())
        }.getOrDefault(FLUENT_LIGHT)
        fun write(context:Context,mode:CourtAppearance){
            context.getSharedPreferences(PREFS,Context.MODE_PRIVATE).edit().putString(KEY,mode.name).apply()
        }
    }
}
