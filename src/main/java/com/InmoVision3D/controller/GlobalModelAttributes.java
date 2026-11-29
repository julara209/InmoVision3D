package com.InmoVision3D.controller;

import com.InmoVision3D.model.Usuario;
import com.InmoVision3D.repository.UsuarioRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.security.core.Authentication;
import org.springframework.stereotype.Controller;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.ModelAttribute;

@ControllerAdvice(annotations = Controller.class)
public class GlobalModelAttributes {

    private final UsuarioRepository usuarioRepository;

    /** Dirección del módulo Django (app.django-url). Los menús enlazan al mapa, la revisión y la carga CSV. */
    @Value("${app.django-url:http://localhost:8000}")
    private String djangoUrl;

    public GlobalModelAttributes(UsuarioRepository usuarioRepository) {
        this.usuarioRepository = usuarioRepository;
    }

    @ModelAttribute("djangoUrl")
    public String djangoUrl() {
        return djangoUrl.replaceAll("/+$", "");
    }

    @ModelAttribute("usuarioActual")
    public Usuario usuarioActual(Authentication authentication) {
        if (authentication == null || !authentication.isAuthenticated()
                || "anonymousUser".equals(authentication.getPrincipal())) {
            return null;
        }
        return usuarioRepository.findByEmail(authentication.getName()).orElse(null);
    }
}
