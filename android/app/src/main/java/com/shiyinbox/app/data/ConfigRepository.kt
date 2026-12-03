package com.shiyinbox.app.data

import android.content.Context
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.emptyPreferences
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import com.shiyinbox.app.model.AppConfig
import com.shiyinbox.app.model.Platform
import java.io.IOException
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.catch
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.flow.map

private val Context.configStore by preferencesDataStore(name = "app_config")

class ConfigRepository(context: Context) {
    private val store = context.applicationContext.configStore
    private val defaults = AppConfig()

    private object Keys {
        val folderUri = stringPreferencesKey("save_folder_uri")
        val folderLabel = stringPreferencesKey("save_folder_label")
        val bilibiliCookie = stringPreferencesKey("bilibili_cookie")
        val douyinCookie = stringPreferencesKey("douyin_cookie")
        val xiaohongshuCookie = stringPreferencesKey("xiaohongshu_cookie")
        val groupByCollection = booleanPreferencesKey("group_by_collection")
        val darkTheme = booleanPreferencesKey("dark_theme")
    }

    private fun read(prefs: Preferences) = AppConfig(
        saveFolderUri = prefs[Keys.folderUri] ?: defaults.saveFolderUri,
        saveFolderLabel = prefs[Keys.folderLabel] ?: defaults.saveFolderLabel,
        bilibiliCookie = prefs[Keys.bilibiliCookie] ?: defaults.bilibiliCookie,
        douyinCookie = prefs[Keys.douyinCookie] ?: defaults.douyinCookie,
        xiaohongshuCookie = prefs[Keys.xiaohongshuCookie] ?: defaults.xiaohongshuCookie,
        groupByCollection = prefs[Keys.groupByCollection] ?: defaults.groupByCollection,
        darkTheme = prefs[Keys.darkTheme]
    )

    val configFlow: Flow<AppConfig> = store.data
        .catch { if (it is IOException) emit(emptyPreferences()) else throw it }
        .map(::read)

    suspend fun cookieFor(platform: Platform): String = configFlow.first().cookieFor(platform)

    suspend fun updateConfig(transform: (AppConfig) -> AppConfig) {
        store.edit { prefs ->
            val updated = transform(read(prefs))
            prefs[Keys.folderUri] = updated.saveFolderUri
            prefs[Keys.folderLabel] = updated.saveFolderLabel
            prefs[Keys.bilibiliCookie] = updated.bilibiliCookie
            prefs[Keys.douyinCookie] = updated.douyinCookie
            prefs[Keys.xiaohongshuCookie] = updated.xiaohongshuCookie
            prefs[Keys.groupByCollection] = updated.groupByCollection
            val theme = updated.darkTheme
            if (theme == null) prefs.remove(Keys.darkTheme) else prefs[Keys.darkTheme] = theme
        }
    }
}
