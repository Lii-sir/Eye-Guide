package com.eyeguide.android.protocol

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

@Serializable data class AuthenticatedUser(@SerialName("user_id") val userId: String, val state: String)
