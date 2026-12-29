"""Offline interface and action-message translations for Forge's seven languages."""
from __future__ import annotations

from forge.languages import LANGUAGES

# English keys provide stable fallbacks. Keep placeholders and technical identifiers intact.
_CODES = ("ne", "hi", "zh", "es", "fr", "it")
_ROWS = '''
Local assistant|स्थानीय सहायक|स्थानीय सहायक|本地助手|Asistente local|Assistant local|Assistente locale
Local session|स्थानीय सत्र|स्थानीय सत्र|本地会话|Sesión local|Session locale|Sessione locale
Interface language|इन्टरफेसको भाषा|इंटरफ़ेस की भाषा|界面语言|Idioma de la interfaz|Langue de l’interface|Lingua dell’interfaccia
Conversation language|कुराकानीको भाषा|बातचीत की भाषा|对话语言|Idioma de conversación|Langue de conversation|Lingua della conversazione
Languages|भाषाहरू|भाषाएँ|语言|Idiomas|Langues|Lingue
Automatic detection|स्वचालित पहिचान|स्वचालित पहचान|自动检测|Detección automática|Détection automatique|Rilevamento automatico
Follow conversation language|कुराकानीको भाषा प्रयोग गर्नुहोस्|बातचीत की भाषा का उपयोग करें|跟随对话语言|Usar idioma de conversación|Suivre la langue de conversation|Segui la lingua di conversazione
Prepare Forge|फोर्ज तयार गर्नुहोस्|Forge तैयार करें|准备 Forge|Preparar Forge|Préparer Forge|Prepara Forge
Install Forge|फोर्ज स्थापना गर्नुहोस्|Forge इंस्टॉल करें|安装 Forge|Instalar Forge|Installer Forge|Installa Forge
Forge settings|फोर्जका सेटिङहरू|Forge सेटिंग्स|Forge 设置|Configuración de Forge|Paramètres de Forge|Impostazioni di Forge
Uninstall Forge|फोर्ज हटाउनुहोस्|Forge अनइंस्टॉल करें|卸载 Forge|Desinstalar Forge|Désinstaller Forge|Disinstalla Forge
Save settings|सेटिङ सुरक्षित गर्नुहोस्|सेटिंग्स सहेजें|保存设置|Guardar configuración|Enregistrer les paramètres|Salva impostazioni
Close wizard|विन्डो बन्द गर्नुहोस्|विंडो बंद करें|关闭窗口|Cerrar asistente|Fermer l’assistant|Chiudi procedura
Choose how your assistant runs on this device.|तपाईंको सहायक यस उपकरणमा कसरी चल्ने छान्नुहोस्।|चुनें कि आपका सहायक इस डिवाइस पर कैसे चले।|选择助手在此设备上的运行方式。|Elige cómo funciona tu asistente en este dispositivo.|Choisissez comment votre assistant fonctionne sur cet appareil.|Scegli come funziona l’assistente su questo dispositivo.
Configure your offline assistant and choose its capabilities.|अफलाइन सहायक र त्यसका सुविधाहरू छान्नुहोस्।|अपना ऑफ़लाइन सहायक और उसकी सुविधाएँ कॉन्फ़िगर करें।|配置离线助手并选择其功能。|Configura tu asistente sin conexión y sus funciones.|Configurez votre assistant hors ligne et ses fonctionnalités.|Configura l’assistente offline e le sue funzionalità.
Manage your local models, audio, desktop access and privacy.|स्थानीय मोडेल, अडियो, डेस्कटप पहुँच र गोपनीयता व्यवस्थापन गर्नुहोस्।|स्थानीय मॉडल, ऑडियो, डेस्कटॉप पहुँच और गोपनीयता प्रबंधित करें।|管理本地模型、音频、桌面访问和隐私。|Gestiona modelos locales, audio, acceso al escritorio y privacidad.|Gérez vos modèles locaux, l’audio, l’accès au bureau et la confidentialité.|Gestisci modelli locali, audio, accesso al desktop e privacy.
Review the installation and choose how to handle your data.|स्थापना जाँच गर्नुहोस् र डाटा के गर्ने छान्नुहोस्।|स्थापना की समीक्षा करें और डेटा का विकल्प चुनें।|查看安装并选择如何处理数据。|Revisa la instalación y elige qué hacer con tus datos.|Vérifiez l’installation et choisissez comment gérer vos données.|Controlla l’installazione e scegli come gestire i dati.
Device|उपकरण|डिवाइस|设备|Dispositivo|Appareil|Dispositivo
CPU|सीपीयू|सीपीयू|处理器|CPU|CPU|CPU
RAM|र्‍याम|रैम|内存|RAM|RAM|RAM
Storage|भण्डारण|स्टोरेज|存储|Almacenamiento|Stockage|Archiviazione
Unknown|अज्ञात|अज्ञात|未知|Desconocido|Inconnu|Sconosciuto
Installation location|स्थापना गर्ने स्थान|स्थापना स्थान|安装位置|Ubicación de instalación|Emplacement d’installation|Posizione di installazione
Data location|डाटा राख्ने स्थान|डेटा स्थान|数据位置|Ubicación de datos|Emplacement des données|Posizione dei dati
Inspect installation|स्थापना जाँच्नुहोस्|स्थापना जाँचें|检查安装|Inspeccionar instalación|Inspecter l’installation|Controlla installazione
Official Ollama installer|आधिकारिक Ollama इन्स्टलर|आधिकारिक Ollama इंस्टॉलर|Ollama 官方安装程序|Instalador oficial de Ollama|Installateur officiel d’Ollama|Installer ufficiale di Ollama
Recheck device|उपकरण पुनः जाँच्नुहोस्|डिवाइस फिर जाँचें|重新检查设备|Revisar dispositivo|Vérifier l’appareil|Ricontrolla dispositivo
Features|सुविधाहरू|सुविधाएँ|功能|Funciones|Fonctionnalités|Funzionalità
Choose what to install|के स्थापना गर्ने छान्नुहोस्|चुनें क्या इंस्टॉल करना है|选择安装内容|Elige qué instalar|Choisissez quoi installer|Scegli cosa installare
Offline voice|अफलाइन आवाज|ऑफ़लाइन आवाज़|离线语音|Voz sin conexión|Voix hors ligne|Voce offline
Desktop overlay|डेस्कटप संकेत|डेस्कटॉप ओवरले|桌面浮层|Indicador de escritorio|Indicateur de bureau|Indicatore desktop
Visible desktop control|देखिने डेस्कटप नियन्त्रण|दृश्यमान डेस्कटॉप नियंत्रण|可见桌面控制|Control visible del escritorio|Contrôle visible du bureau|Controllo visibile del desktop
Wake phrase|सहायक जगाउने शब्द|जगाने वाला वाक्यांश|唤醒词|Frase de activación|Phrase d’activation|Frase di attivazione
Piper fallback|वैकल्पिक Piper आवाज|वैकल्पिक Piper आवाज़|Piper 备用语音|Voz alternativa Piper|Voix de secours Piper|Voce alternativa Piper
Download selected AI models|छानिएका AI मोडेल डाउनलोड गर्नुहोस्|चुने हुए AI मॉडल डाउनलोड करें|下载选定的 AI 模型|Descargar modelos de IA elegidos|Télécharger les modèles IA choisis|Scarica i modelli IA scelti
Prepare voice assets|आवाजका मोडेल तयार गर्नुहोस्|आवाज़ मॉडल तैयार करें|准备语音资源|Preparar recursos de voz|Préparer les ressources vocales|Prepara risorse vocali
Application shortcut|एपको सर्टकट|ऐप शॉर्टकट|应用快捷方式|Acceso directo|Raccourci d’application|Collegamento app
Start with system|सिस्टमसँगै सुरु गर्नुहोस्|सिस्टम के साथ शुरू करें|随系统启动|Iniciar con el sistema|Démarrer avec le système|Avvia con il sistema
Model profile|मोडेल प्रोफाइल|मॉडल प्रोफ़ाइल|模型配置|Perfil de modelo|Profil de modèle|Profilo modello
AI model preset|AI मोडेलको विकल्प|AI मॉडल प्रीसेट|AI 模型预设|Preajuste del modelo de IA|Préréglage du modèle IA|Preimpostazione modello IA
Custom|अनुकूलित|कस्टम|自定义|Personalizado|Personnalisé|Personalizzato
Models and resources|मोडेल र स्रोतहरू|मॉडल और संसाधन|模型与资源|Modelos y recursos|Modèles et ressources|Modelli e risorse
Privacy and storage|गोपनीयता र भण्डारण|गोपनीयता और स्टोरेज|隐私与存储|Privacidad y almacenamiento|Confidentialité et stockage|Privacy e archiviazione
Desktop and research|डेस्कटप र अनुसन्धान|डेस्कटॉप और शोध|桌面与研究|Escritorio e investigación|Bureau et recherche|Desktop e ricerca
Voice and audio|आवाज र अडियो|आवाज़ और ऑडियो|语音与音频|Voz y audio|Voix et audio|Voce e audio
Planning model|योजना बनाउने मोडेल|योजना मॉडल|规划模型|Modelo de planificación|Modèle de planification|Modello di pianificazione
Fast response model|छिटो जवाफ दिने मोडेल|तेज़ उत्तर मॉडल|快速响应模型|Modelo de respuesta rápida|Modèle de réponse rapide|Modello di risposta rapida
Memory model|स्मृति मोडेल|मेमोरी मॉडल|记忆模型|Modelo de memoria|Modèle de mémoire|Modello di memoria
Speech recognition model|बोली चिन्ने मोडेल|वाक् पहचान मॉडल|语音识别模型|Modelo de reconocimiento de voz|Modèle de reconnaissance vocale|Modello di riconoscimento vocale
Kokoro voice|Kokoro आवाज|Kokoro आवाज़|Kokoro 语音|Voz Kokoro|Voix Kokoro|Voce Kokoro
Voice language|आवाजको भाषा|आवाज़ की भाषा|语音语言|Idioma de voz|Langue de la voix|Lingua della voce
Voice nepali speaker|नेपाली वक्ता|नेपाली वक्ता|尼泊尔语说话人|Locutor nepalí|Voix népalaise|Voce nepalese
Recognition language|बोली चिन्ने भाषा|पहचान की भाषा|识别语言|Idioma de reconocimiento|Langue de reconnaissance|Lingua di riconoscimento
Microphone|माइक्रोफोन|माइक्रोफ़ोन|麦克风|Micrófono|Microphone|Microfono
Speaker|स्पिकर|स्पीकर|扬声器|Altavoz|Haut-parleur|Altoparlante
Test audio|अडियो परीक्षण|ऑडियो जाँच|测试音频|Probar audio|Tester l’audio|Prova audio
Test microphone|माइक्रोफोन परीक्षण गर्नुहोस्|माइक्रोफ़ोन जाँचें|测试麦克风|Probar micrófono|Tester le microphone|Prova microfono
Test speaker|स्पिकर परीक्षण गर्नुहोस्|स्पीकर जाँचें|测试扬声器|Probar altavoz|Tester le haut-parleur|Prova altoparlante
Live audio level|प्रत्यक्ष अडियो स्तर|लाइव ऑडियो स्तर|实时音量|Nivel de audio en vivo|Niveau audio en direct|Livello audio in tempo reale
Ready to test audio.|अडियो परीक्षण गर्न तयार।|ऑडियो जाँच के लिए तैयार।|准备测试音频。|Listo para probar el audio.|Prêt à tester l’audio.|Pronto per provare l’audio.
Speak after the Listening status appears. Audio is processed locally and discarded.|सुन्दैछ देखिएपछि बोल्नुहोस्। अडियो यही उपकरणमा प्रशोधन गरेर हटाइन्छ।|सुनने की स्थिति दिखने पर बोलें। ऑडियो स्थानीय रूप से संसाधित और हटाया जाता है।|显示正在聆听后请讲话。音频仅在本地处理并删除。|Habla cuando aparezca Escuchando. El audio se procesa localmente y se descarta.|Parlez quand Écoute apparaît. L’audio est traité localement puis supprimé.|Parla quando appare Ascolto. L’audio viene elaborato localmente e scartato.
Preparing local audio…|स्थानीय अडियो तयार गर्दै…|स्थानीय ऑडियो तैयार हो रहा है…|正在准备本地音频…|Preparando audio local…|Préparation de l’audio local…|Preparazione audio locale…
Speak your goal|आफ्नो अनुरोध बोल्नुहोस्|अपना अनुरोध बोलें|请说出您的请求|Di tu solicitud|Dites votre demande|Pronuncia la richiesta
Transcribing locally…|यही उपकरणमा बोली लेख्दै…|स्थानीय रूप से लिप्यंतरण…|正在本地转录…|Transcribiendo localmente…|Transcription locale…|Trascrizione locale…
Checking unclear speech…|अस्पष्ट बोली फेरि जाँच्दै…|अस्पष्ट आवाज़ फिर जाँच रहे हैं…|正在复核不清晰的语音…|Revisando voz poco clara…|Vérification de la parole incertaine…|Verifica del parlato poco chiaro…
Preparing voice…|आवाज तयार गर्दै…|आवाज़ तैयार हो रही है…|正在准备语音…|Preparando voz…|Préparation de la voix…|Preparazione voce…
Listening|सुन्दैछ|सुन रहा है|正在聆听|Escuchando|Écoute|Ascolto
Speaking|बोल्दैछ|बोल रहा है|正在说话|Hablando|Parole|Parlando
Thinking|सोच्दैछ|सोच रहा है|正在思考|Pensando|Réflexion|Elaborazione
Working|काम हुँदैछ|काम हो रहा है|处理中|Procesando|En cours|In corso
Complete|पूरा भयो|पूरा हुआ|完成|Completo|Terminé|Completato
Action needs attention|ध्यान दिनुपर्ने काम|कार्रवाई पर ध्यान दें|操作需要处理|La acción requiere atención|Action à vérifier|Azione da verificare
Review settings|सेटिङ जाँच्नुहोस्|सेटिंग्स देखें|检查设置|Revisar configuración|Vérifier les paramètres|Controlla impostazioni
Cancel|रद्द गर्नुहोस्|रद्द करें|取消|Cancelar|Annuler|Annulla
Recorded and learned data|रेकर्ड गरिएको र सिकेको डाटा|रिकॉर्ड और सीखा डेटा|记录与学习的数据|Datos grabados y aprendidos|Données enregistrées et apprises|Dati registrati e appresi
Keep my data|मेरो डाटा राख्नुहोस्|मेरा डेटा रखें|保留我的数据|Conservar mis datos|Conserver mes données|Conserva i miei dati
Delete recorded and learned data|रेकर्ड गरिएको र सिकेको डाटा मेटाउनुहोस्|रिकॉर्ड और सीखा डेटा हटाएँ|删除记录与学习的数据|Eliminar datos grabados y aprendidos|Supprimer les données enregistrées et apprises|Elimina dati registrati e appresi
Retain data and project workspaces.|डाटा र परियोजनाका फाइल राख्नुहोस्।|डेटा और प्रोजेक्ट कार्यक्षेत्र रखें।|保留数据和项目工作区。|Conserva los datos y proyectos.|Conservez les données et espaces de projet.|Conserva dati e aree di progetto.
Remove Forge's managed personal data. Preserve project workspaces.|फोर्जको व्यवस्थापनमा रहेको व्यक्तिगत डाटा मेटाउनुहोस्। परियोजनाका फाइल सुरक्षित राख्नुहोस्।|Forge का प्रबंधित निजी डेटा हटाएँ। प्रोजेक्ट कार्यक्षेत्र रखें।|删除 Forge 管理的个人数据，保留项目工作区。|Elimina datos personales de Forge y conserva los proyectos.|Supprimez les données personnelles gérées par Forge et conservez les projets.|Elimina i dati personali gestiti da Forge e conserva i progetti.
Type DELETE to confirm|पुष्टि गर्न DELETE लेख्नुहोस्|पुष्टि के लिए DELETE लिखें|输入 DELETE 确认|Escribe DELETE para confirmar|Tapez DELETE pour confirmer|Digita DELETE per confermare
Backup archive (optional)|ब्याकअप (वैकल्पिक)|बैकअप (वैकल्पिक)|备份归档（可选）|Archivo de copia (opcional)|Archive de sauvegarde (facultative)|Archivio di backup (facoltativo)
Choose a new archive outside the data directory.|डाटा फोल्डरभन्दा बाहिर नयाँ ब्याकअप छान्नुहोस्।|डेटा फ़ोल्डर के बाहर नई फ़ाइल चुनें।|在数据目录之外选择新归档。|Elige un archivo fuera del directorio de datos.|Choisissez une nouvelle archive hors du dossier de données.|Scegli un nuovo archivio fuori dalla directory dei dati.
Permission required|अनुमति आवश्यक छ|अनुमति आवश्यक है|需要授权|Se necesita permiso|Autorisation requise|Autorizzazione richiesta
Administrator permission|प्रशासकको अनुमति|व्यवस्थापक अनुमति|管理员权限|Permiso de administrador|Autorisation administrateur|Autorizzazione amministratore
Allow|अनुमति दिनुहोस्|अनुमति दें|允许|Permitir|Autoriser|Consenti
Deny|अस्वीकार गर्नुहोस्|अस्वीकार करें|拒绝|Denegar|Refuser|Nega
Memory updated|स्मृति अपडेट भयो|मेमोरी अपडेट हुई|记忆已更新|Memoria actualizada|Mémoire mise à jour|Memoria aggiornata
Application updates available|एपका अपडेट उपलब्ध छन्|ऐप अपडेट उपलब्ध हैं|应用更新可用|Actualizaciones disponibles|Mises à jour disponibles|Aggiornamenti disponibili
Research evidence ready|अनुसन्धानका प्रमाण तयार छन्|शोध के प्रमाण तैयार हैं|研究证据已就绪|Evidencia de investigación lista|Preuves de recherche prêtes|Evidenze della ricerca pronte
Opened {app} through the desktop launcher.|डेस्कटप मेनुबाट {app} खोलियो।|डेस्कटॉप लॉन्चर से {app} खोला गया।|已通过桌面启动器打开 {app}。|Se abrió {app} mediante el lanzador del escritorio.|{app} a été ouvert via le lanceur du bureau.|{app} è stato aperto dal menu del desktop.
I could not find an installed application matching {name}.|{name} नाम मिल्ने स्थापित एप भेटिनँ।|{name} से मिलता-जुलता इंस्टॉल ऐप नहीं मिला।|找不到与 {name} 匹配的已安装应用。|No encontré una aplicación instalada que coincida con {name}.|Je n’ai trouvé aucune application installée correspondant à {name}.|Non ho trovato un’applicazione installata corrispondente a {name}.
{name} is unavailable. Installed alternatives: {choices}.|{name} उपलब्ध छैन। स्थापित विकल्पहरू: {choices}।|{name} उपलब्ध नहीं है। इंस्टॉल विकल्प: {choices}।|{name} 不可用。已安装的替代应用：{choices}。|{name} no está disponible. Alternativas instaladas: {choices}.|{name} est indisponible. Alternatives installées : {choices}.|{name} non è disponibile. Alternative installate: {choices}.
Installed alternatives:|स्थापित विकल्पहरू:|इंस्टॉल विकल्प:|已安装的替代应用：|Alternativas instaladas:|Alternatives installées :|Alternative installate:
Choose a browser number, or Enter to cancel: |ब्राउजरको नम्बर छान्नुहोस् वा रद्द गर्न Enter थिच्नुहोस्: |ब्राउज़र का नंबर चुनें या रद्द करने के लिए Enter दबाएँ: |选择浏览器编号，或按 Enter 取消：|Elige el número del navegador o pulsa Enter para cancelar: |Choisissez le numéro du navigateur ou Entrée pour annuler : |Scegli il numero del browser o premi Invio per annullare: 
You control authentication. Forge will not receive your password.|प्रमाणीकरण तपाईंको नियन्त्रणमा छ। फोर्जले तपाईंको पासवर्ड प्राप्त गर्दैन।|प्रमाणीकरण आपके नियंत्रण में है। Forge आपका पासवर्ड प्राप्त नहीं करेगा।|您控制身份验证。Forge 不会获取您的密码。|Tú controlas la autenticación. Forge no recibe tu contraseña.|Vous contrôlez l’authentification. Forge ne reçoit pas votre mot de passe.|Controlli tu l’autenticazione. Forge non riceve la tua password.
Administrative request declined or expired. No changes were made.|प्रशासक अनुमति अस्वीकार भयो वा समय सकियो। कुनै परिवर्तन गरिएन।|व्यवस्थापक अनुमति अस्वीकार हुई या समाप्त हो गई। कोई बदलाव नहीं हुआ।|管理员授权已拒绝或过期。未进行任何更改。|Solicitud administrativa rechazada o caducada. No se realizaron cambios.|Demande administrateur refusée ou expirée. Aucun changement effectué.|Richiesta amministratore rifiutata o scaduta. Nessuna modifica effettuata.
User authorization received. Please perform the exact action in your trusted system terminal: {action}|तपाईंको अनुमति प्राप्त भयो। विश्वासिलो सिस्टम टर्मिनलमा यो ठ्याक्कै काम गर्नुहोस्: {action}|आपकी अनुमति मिली। विश्वसनीय सिस्टम टर्मिनल में यही कार्रवाई करें: {action}|已收到您的授权。请在可信系统终端执行确切操作：{action}|Autorización recibida. Ejecuta la acción exacta en tu terminal de confianza: {action}|Autorisation reçue. Effectuez l’action exacte dans votre terminal système de confiance : {action}|Autorizzazione ricevuta. Esegui l’azione esatta nel terminale di sistema fidato: {action}
I need online sources to verify this answer. Allow a bounded research session?|यो जवाफ जाँच्न अनलाइन स्रोत चाहिन्छ। सीमित अनुसन्धान गर्न अनुमति दिनुहुन्छ?|इस उत्तर की पुष्टि के लिए ऑनलाइन स्रोत चाहिए। सीमित शोध की अनुमति दें?|需要在线来源核实答案。允许有范围限制的研究吗？|Necesito fuentes en línea para verificar la respuesta. ¿Permites una investigación limitada?|J’ai besoin de sources en ligne pour vérifier la réponse. Autorisez-vous une recherche limitée ?|Servono fonti online per verificare la risposta. Consenti una ricerca limitata?
Research was declined. I cannot verify the answer from online sources.|अनुसन्धानको अनुमति दिइएन। अनलाइन स्रोतबाट जवाफ जाँच्न सकिनँ।|शोध अस्वीकार हुआ। ऑनलाइन स्रोतों से उत्तर की पुष्टि नहीं कर सकता।|研究请求被拒绝。无法通过在线来源核实答案。|Se rechazó la investigación. No puedo verificar la respuesta en línea.|La recherche a été refusée. Je ne peux pas vérifier la réponse en ligne.|Ricerca rifiutata. Non posso verificare la risposta online.
Source retrieval was declined.|स्रोत हेर्ने अनुमति अस्वीकार भयो।|स्रोत प्राप्त करने की अनुमति अस्वीकार हुई।|来源访问请求被拒绝。|Se rechazó la consulta de fuentes.|La consultation des sources a été refusée.|Consultazione delle fonti rifiutata.
Online research is disabled in settings.|सेटिङमा अनलाइन अनुसन्धान बन्द छ।|सेटिंग्स में ऑनलाइन शोध बंद है।|设置中已禁用在线研究。|La investigación en línea está desactivada.|La recherche en ligne est désactivée.|La ricerca online è disattivata.
No usable evidence was returned by the approved sources.|अनुमति दिइएका स्रोतबाट उपयोगी प्रमाण भेटिएन।|स्वीकृत स्रोतों से उपयोगी प्रमाण नहीं मिला।|批准的来源未返回可用证据。|Las fuentes aprobadas no aportaron evidencia útil.|Les sources autorisées n’ont fourni aucune preuve exploitable.|Le fonti autorizzate non hanno fornito evidenze utili.
No speech detected. Try again.|बोली भेटिएन। फेरि प्रयास गर्नुहोस्।|कोई आवाज़ नहीं मिली। फिर कोशिश करें।|未检测到语音，请重试。|No se detectó voz. Inténtalo de nuevo.|Aucune parole détectée. Réessayez.|Nessuna voce rilevata. Riprova.
No recognizable speech. Try again.|बोली चिन्न सकिएन। फेरि प्रयास गर्नुहोस्।|बोली पहचानी नहीं गई। फिर कोशिश करें।|未识别到清晰语音，请重试。|No se reconoció la voz. Inténtalo de nuevo.|Parole non reconnue. Réessayez.|Voce non riconosciuta. Riprova.
Heard: {text}|सुनिएको: {text}|सुना: {text}|听到：{text}|Escuché: {text}|Entendu : {text}|Ho sentito: {text}
Use this request? [y/N/e to edit] |यो अनुरोध प्रयोग गर्ने? [y/N/e सच्याउन] |यह अनुरोध इस्तेमाल करें? [y/N/e संपादित करें] |使用此请求？[y/N/e 编辑] |¿Usar esta petición? [y/N/e editar] |Utiliser cette demande ? [y/N/e modifier] |Usare questa richiesta? [y/N/e modifica] 
Did you mean: {text}?|तपाईंले {text} भन्न खोज्नुभएको हो?|क्या आपका मतलब {text} था?|您是指 {text} 吗？|¿Te referías a {text}?|Vouliez-vous dire {text} ?|Intendevi {text}?
Corrected request: |सच्याइएको अनुरोध: |सुधारा हुआ अनुरोध: |更正请求：|Petición corregida: |Demande corrigée : |Richiesta corretta: 
Planning your project…|तपाईंको परियोजनाको योजना बनाउँदै…|आपके प्रोजेक्ट की योजना बन रही है…|正在规划项目…|Planificando tu proyecto…|Planification de votre projet…|Pianificazione del progetto…
Your project is finished. I completed {done} of {total} steps.|तपाईंको परियोजना सकियो। {total} मध्ये {done} चरण पूरा भए।|आपका प्रोजेक्ट पूरा है। {total} में से {done} चरण पूरे हुए।|项目已完成。已完成 {total} 步中的 {done} 步。|Tu proyecto ha terminado. Completé {done} de {total} pasos.|Votre projet est terminé. {done} étapes sur {total} ont été réalisées.|Il progetto è terminato. Ho completato {done} di {total} passaggi.
I created a plan with {total} steps. It is ready for review.|मैले {total} चरणको योजना बनाएँ। जाँच गर्न तयार छ।|मैंने {total} चरणों की योजना बनाई है। समीक्षा के लिए तैयार है।|已创建包含 {total} 步的计划，等待审核。|Creé un plan de {total} pasos. Está listo para revisar.|J’ai créé un plan de {total} étapes, prêt à être vérifié.|Ho creato un piano di {total} passaggi, pronto da rivedere.
The plan is paused. You can resume it from the terminal when you are ready.|योजना रोकिएको छ। तयार भएपछि टर्मिनलबाट फेरि सुरु गर्न सक्नुहुन्छ।|योजना रुकी हुई है। तैयार होने पर टर्मिनल से जारी रखें।|计划已暂停。准备好后可从终端继续。|El plan está pausado. Puedes retomarlo desde la terminal.|Le plan est en pause. Reprenez-le depuis le terminal quand vous êtes prêt.|Il piano è in pausa. Puoi riprenderlo dal terminale quando sei pronto.
The plan was aborted. The completed work has been saved.|योजना रद्द भयो। पूरा भएको काम सुरक्षित छ।|योजना रद्द हुई। पूरा काम सहेजा गया है।|计划已中止。已完成的工作已保存。|El plan fue cancelado. El trabajo completado se guardó.|Le plan a été annulé. Le travail accompli est enregistré.|Il piano è stato annullato. Il lavoro completato è salvato.
The plan stopped with an error. I saved the progress and the terminal has the details.|त्रुटिका कारण योजना रोकियो। प्रगति सुरक्षित छ र विवरण टर्मिनलमा छ।|त्रुटि के कारण योजना रुक गई। प्रगति सहेजी गई है और विवरण टर्मिनल में है।|计划因错误停止。进度已保存，详情见终端。|El plan se detuvo por un error. Guardé el progreso; consulta la terminal.|Le plan s’est arrêté sur une erreur. La progression est enregistrée, consultez le terminal.|Il piano si è fermato per un errore. I progressi sono salvati; consulta il terminale.
'''


_ROWS += """
Llm provider|AI सेवा प्रदायक|AI प्रदाता|AI 提供方|Proveedor de IA|Fournisseur IA|Fornitore IA
Provider endpoint|सेवा ठेगाना|सेवा पता|服务端点|Punto de acceso|Point d’accès|Endpoint del servizio
Llm context tokens|मोडेल सन्दर्भ टोकन|मॉडल संदर्भ टोकन|模型上下文令牌|Tokens de contexto|Jetons de contexte|Token di contesto
Llm timeout|AI प्रतिक्रिया समय सीमा|AI समय सीमा|AI 超时时间|Tiempo límite de IA|Délai IA|Timeout IA
Llm threads|AI थ्रेडहरू|AI थ्रेड|AI 线程|Hilos de IA|Threads IA|Thread IA
Llm keep alive seconds|मोडेल सक्रिय रहने सेकेन्ड|मॉडल सक्रिय रहने के सेकंड|模型保留秒数|Segundos de retención del modelo|Secondes de maintien du modèle|Secondi di mantenimento modello
Max steps|अधिकतम चरण|अधिकतम चरण|最大步骤数|Pasos máximos|Étapes maximales|Passaggi massimi
Max replans|अधिकतम पुनःयोजना|अधिकतम पुनर्योजनाएँ|最大重规划次数|Replanificaciones máximas|Replanifications maximales|Ripianificazioni massime
Max tool calls|अधिकतम उपकरण प्रयोग|अधिकतम टूल कॉल|最大工具调用次数|Llamadas a herramientas máximas|Appels d’outils maximaux|Chiamate strumenti massime
Max wall seconds|अधिकतम कुल समय (सेकेन्ड)|अधिकतम कुल समय (सेकंड)|最大总时间（秒）|Tiempo total máximo (s)|Temps total maximal (s)|Tempo totale massimo (s)
Step timeout|चरणको समय सीमा|चरण समय सीमा|步骤超时|Tiempo límite por paso|Délai par étape|Timeout passaggio
Result chars|नतिजाका अक्षर|परिणाम के अक्षर|结果字符数|Caracteres del resultado|Caractères du résultat|Caratteri risultato
Auto approve low|कम जोखिम स्वचालित अनुमति|कम जोखिम स्वतः अनुमति|自动批准低风险操作|Aprobar riesgo bajo automáticamente|Approuver automatiquement le risque faible|Approva automaticamente rischio basso
Parallel workers|समानान्तर कामदार|समानांतर वर्कर|并行工作线程|Procesos paralelos|Tâches parallèles|Processi paralleli
Web enabled|वेब अनुमति सक्रिय|वेब सक्षम|启用网页访问|Web habilitada|Web activé|Web abilitato
Ipc port|IPC पोर्ट|IPC पोर्ट|IPC 端口|Puerto IPC|Port IPC|Porta IPC
IPC token|IPC टोकन|IPC टोकन|IPC 令牌|Token IPC|Jeton IPC|Token IPC
Provider API key|सेवा API कुञ्जी|प्रदाता API कुंजी|提供方 API 密钥|Clave API del proveedor|Clé API du fournisseur|Chiave API del fornitore
Ollama url|Ollama ठेगाना|Ollama पता|Ollama 地址|URL de Ollama|URL Ollama|URL Ollama
Voice threads|आवाजका थ्रेडहरू|आवाज़ थ्रेड|语音线程|Hilos de voz|Threads vocaux|Thread voce
Voice max seconds|अधिकतम बोल्ने समय (सेकेन्ड)|अधिकतम बोलने का समय (सेकंड)|最大语音时长（秒）|Tiempo máximo de voz (s)|Durée vocale maximale (s)|Durata vocale massima (s)
Voice tts engine|आवाज बनाउने इन्जिन|वाक् संश्लेषण इंजन|语音合成引擎|Motor de síntesis de voz|Moteur de synthèse vocale|Motore di sintesi vocale
Voice wake word|सहायक जगाउने शब्द|जगाने वाला शब्द|语音唤醒词|Palabra de activación|Mot d’activation|Parola di attivazione
Voice wake threshold|जगाउने संवेदनशीलता|सक्रियण संवेदनशीलता|唤醒阈值|Umbral de activación|Seuil d’activation|Soglia di attivazione
Reduce motion|एनिमेसन कम गर्नुहोस्|एनीमेशन कम करें|减少动态效果|Reducir movimiento|Réduire les animations|Riduci movimento
End-of-speech delay (ms)|बोली सकिएपछिको ढिलाइ (ms)|बोली समाप्ति विलंब (ms)|语音结束延迟 (ms)|Retardo de fin de voz (ms)|Délai de fin de parole (ms)|Ritardo fine voce (ms)
Voice beam size|बोली पहिचान बीम आकार|पहचान बीम आकार|语音识别束宽|Tamaño de haz de reconocimiento|Taille du faisceau de reconnaissance|Dimensione fascio di riconoscimento
Voice keep loaded|आवाज मोडेल सक्रिय राख्नुहोस्|आवाज़ मॉडल लोड रखें|保持语音模型加载|Mantener modelo de voz cargado|Maintenir le modèle vocal chargé|Mantieni caricato modello voce
Additional recognition vocabulary (comma-separated)|थप पहिचान शब्दहरू (अल्पविरामले छुट्याउनुहोस्)|अतिरिक्त पहचान शब्द (अल्पविराम से अलग)|额外识别词汇（逗号分隔）|Vocabulario adicional (separado por comas)|Vocabulaire supplémentaire (séparé par virgules)|Vocabolario aggiuntivo (separato da virgole)
Desktop control|डेस्कटप नियन्त्रण|डेस्कटॉप नियंत्रण|桌面控制|Control de escritorio|Contrôle du bureau|Controllo desktop
Pointer animation duration (ms)|कर्सरको एनिमेसन समय (ms)|कर्सर एनीमेशन समय (ms)|指针动画时长 (ms)|Duración de animación del puntero (ms)|Durée d’animation du pointeur (ms)|Durata animazione puntatore (ms)
Research enabled|अनुसन्धान सक्रिय|शोध सक्षम|启用研究|Investigación habilitada|Recherche activée|Ricerca abilitata
Research save facts|प्रमाणित तथ्य सुरक्षित गर्नुहोस्|सत्यापित तथ्य सहेजें|保存核实事实|Guardar hechos verificados|Enregistrer les faits vérifiés|Salva fatti verificati
Research max sources|अधिकतम अनुसन्धान स्रोत|अधिकतम शोध स्रोत|最大研究来源数|Fuentes máximas|Sources maximales|Fonti massime
Check cached application updates in the background|पृष्ठभूमिमा उपलब्ध एप अपडेट जाँच्नुहोस्|पृष्ठभूमि में कैश ऐप अपडेट जाँचें|后台检查缓存的应用更新|Comprobar actualizaciones en segundo plano|Vérifier les mises à jour en arrière-plan|Controlla aggiornamenti in background
Update check interval (minutes)|अपडेट जाँच अन्तराल (मिनेट)|अपडेट जाँच अंतराल (मिनट)|更新检查间隔（分钟）|Intervalo de actualizaciones (minutos)|Intervalle de vérification (minutes)|Intervallo aggiornamenti (minuti)
Offline voice assets ready.|अफलाइन आवाज तयार छ।|ऑफ़लाइन आवाज़ तैयार है।|离线语音资源已就绪。|Recursos de voz listos.|Ressources vocales prêtes.|Risorse vocali offline pronte.
Your personal workspaces are preserved.|तपाईंका व्यक्तिगत परियोजना फाइल सुरक्षित रहनेछन्।|आपके निजी कार्यक्षेत्र सुरक्षित रहेंगे।|您的个人工作区将保留。|Se conservan tus espacios de trabajo.|Vos espaces personnels sont conservés.|Le aree di lavoro personali sono conservate.
Install into a dedicated user directory.|आफ्नो छुट्टै फोल्डरमा स्थापना गर्नुहोस्।|अलग उपयोगकर्ता फ़ोल्डर में इंस्टॉल करें।|安装到专用用户目录。|Instalar en una carpeta de usuario dedicada.|Installer dans un dossier utilisateur dédié.|Installa in una directory utente dedicata.
Changes apply to new Forge sessions.|परिवर्तन नयाँ फोर्ज सत्रमा लागू हुन्छन्।|बदलाव नए Forge सत्रों पर लागू होंगे।|更改在新 Forge 会话中生效。|Los cambios se aplican a nuevas sesiones.|Les changements s’appliquent aux nouvelles sessions.|Le modifiche si applicano alle nuove sessioni.
Data retention|डाटा सुरक्षित राख्ने विकल्प|डेटा संरक्षण|数据保留|Retención de datos|Conservation des données|Conservazione dati
No running local Ollama model catalog detected.|स्थानीय Ollama मोडेल सूची भेटिएन।|स्थानीय Ollama मॉडल सूची नहीं मिली।|未检测到运行中的本地 Ollama 模型目录。|No se detectó catálogo local de Ollama.|Aucun catalogue Ollama local actif détecté.|Nessun catalogo Ollama locale attivo rilevato.
Choose whether to retain your audio assets, transcripts, facts, embeddings and plan history for a future installation.|भविष्यको स्थापनाका लागि आवाजका मोडेल, लिपि, तथ्य, स्मृति र योजनाको इतिहास राख्ने वा हटाउने छान्नुहोस्।|भविष्य की स्थापना के लिए ऑडियो, लिपि, तथ्य, एम्बेडिंग और योजना इतिहास रखने का विकल्प चुनें।|选择是否保留音频资源、转录、事实、嵌入和计划历史供未来安装使用。|Elige si quieres conservar audio, transcripciones, hechos, vectores e historial para una instalación futura.|Choisissez si vous souhaitez conserver audio, transcriptions, faits, vecteurs et historique des plans pour une future installation.|Scegli se conservare audio, trascrizioni, fatti, vettori e cronologia dei piani per una futura installazione.
Type DELETE to confirm removal of recorded and learned data.|रेकर्ड गरिएको र सिकेको डाटा मेटाउन DELETE लेख्नुहोस्।|रिकॉर्ड और सीखा डेटा हटाने के लिए DELETE लिखें।|输入 DELETE 确认删除记录与学习的数据。|Escribe DELETE para confirmar la eliminación de datos grabados y aprendidos.|Tapez DELETE pour confirmer la suppression des données.|Digita DELETE per confermare l’eliminazione dei dati registrati e appresi.
Forge wizard closed. You may close this tab.|फोर्जको सेटअप बन्द भयो। यो ट्याब बन्द गर्न सक्नुहुन्छ।|Forge विज़ार्ड बंद हुआ। यह टैब बंद कर सकते हैं।|Forge 向导已关闭，可以关闭此标签页。|El asistente de Forge está cerrado. Puedes cerrar esta pestaña.|L’assistant Forge est fermé. Vous pouvez fermer cet onglet.|La procedura Forge è chiusa. Puoi chiudere questa scheda.
Natural Kokoro speech and Whisper recognition|प्राकृतिक Kokoro/Piper आवाज र Whisper पहिचान|प्राकृतिक Kokoro/Piper आवाज़ और Whisper पहचान|自然 Kokoro/Piper 语音与 Whisper 识别|Voz natural Kokoro/Piper y reconocimiento Whisper|Voix naturelle Kokoro/Piper et reconnaissance Whisper|Voce naturale Kokoro/Piper e riconoscimento Whisper
Animated listening and speaking subtitles|सुन्ने र बोल्ने चलायमान संकेत तथा उपशीर्षक|सुनने और बोलने के एनिमेटेड उपशीर्षक|动态聆听与说话字幕|Subtítulos animados al escuchar y hablar|Sous-titres animés d’écoute et de parole|Sottotitoli animati di ascolto e parlato
Keyboard, mouse and local screen recognition|किबोर्ड, माउस र स्थानीय स्क्रिन पहिचान|कीबोर्ड, माउस और स्थानीय स्क्रीन पहचान|键盘、鼠标和本地屏幕识别|Teclado, ratón y reconocimiento local de pantalla|Clavier, souris et reconnaissance locale de l’écran|Tastiera, mouse e riconoscimento locale dello schermo
Listen for the optional wake word|वैकल्पिक जगाउने शब्द सुन्नुहोस्|वैकल्पिक जागरण शब्द सुनें|监听可选唤醒词|Escuchar palabra de activación opcional|Écouter le mot d’activation facultatif|Ascolta la parola di attivazione facoltativa
An additional offline speaking voice|थप अफलाइन बोल्ने आवाज|अतिरिक्त ऑफ़लाइन आवाज़|额外的离线语音|Una voz adicional sin conexión|Une voix hors ligne supplémentaire|Una voce offline aggiuntiva
Reuse local Ollama assets when available|स्थानीय Ollama मोडेल पुनः प्रयोग गर्नुहोस्|उपलब्ध स्थानीय Ollama मॉडल दोबारा उपयोग करें|重复使用可用的本地 Ollama 模型|Reutiliza modelos locales de Ollama|Réutilisez les modèles Ollama locaux disponibles|Riutilizza i modelli Ollama locali disponibili
Download the selected speech models|छानिएका बोली मोडेल डाउनलोड गर्नुहोस्|चुने गए वाक् मॉडल डाउनलोड करें|下载选定的语音模型|Descarga los modelos de voz elegidos|Téléchargez les modèles vocaux choisis|Scarica i modelli vocali selezionati
Add Forge to your application menu|एप मेनुमा फोर्ज थप्नुहोस्|ऐप मेनू में Forge जोड़ें|将 Forge 添加到应用菜单|Añade Forge al menú de aplicaciones|Ajoutez Forge au menu des applications|Aggiungi Forge al menu delle applicazioni
Launch Forge when you sign in|लगइन गर्दा फोर्ज सुरु गर्नुहोस्|लॉगिन पर Forge शुरू करें|登录时启动 Forge|Inicia Forge al iniciar sesión|Lancez Forge à la connexion|Avvia Forge all’accesso
Approve these exact source pages for retrieval. Transparent mode also opens them in a fresh visible browser profile, where pages may load resources or redirect.|यी ठ्याक्कै स्रोत पृष्ठहरू पढ्न अनुमति दिनुहोस्। पारदर्शी मोडमा नयाँ देखिने ब्राउजरमा खुल्छन् र पृष्ठले थप स्रोत लोड वा रिडाइरेक्ट गर्न सक्छ।|इन सटीक स्रोत पृष्ठों को पढ़ने की अनुमति दें। पारदर्शी मोड उन्हें नए ब्राउज़र प्रोफ़ाइल में खोलता है, जहाँ पृष्ठ संसाधन लोड या रीडायरेक्ट कर सकते हैं।|批准读取这些确切来源页面。透明模式也会在新可见浏览器配置中打开页面，页面可能加载资源或重定向。|Aprueba la lectura de estas páginas exactas. El modo transparente también las abre en un perfil visible nuevo, donde pueden cargar recursos o redirigir.|Autorisez la lecture de ces pages exactes. Le mode transparent les ouvre aussi dans un nouveau profil visible ; les pages peuvent charger des ressources ou rediriger.|Autorizza la lettura di queste pagine esatte. La modalità trasparente le apre anche in un nuovo profilo visibile, dove possono caricare risorse o reindirizzare.
This source redirected to a different address. Allow retrieval of that exact destination?|यो स्रोत अर्को ठेगानामा रिडाइरेक्ट भयो। त्यो ठ्याक्कै ठेगाना पढ्न अनुमति दिनुहुन्छ?|यह स्रोत दूसरे पते पर रीडायरेक्ट हुआ। उस सटीक गंतव्य की अनुमति दें?|此来源重定向到其他地址。允许读取该确切目标吗？|La fuente redirigió a otra dirección. ¿Permites consultar ese destino exacto?|La source a redirigé vers une autre adresse. Autorisez-vous cette destination exacte ?|La fonte ha reindirizzato a un altro indirizzo. Consenti l’accesso a quella destinazione esatta?
Check Flatpak's configured remotes for available application updates. This will not install anything.|एप अपडेटका लागि Flatpak का स्रोत जाँच्ने अनुमति दिनुहोस्। यसले केही स्थापना गर्दैन।|उपलब्ध ऐप अपडेट के लिए Flatpak स्रोत जाँचें। इससे कुछ इंस्टॉल नहीं होगा।|检查 Flatpak 配置的远程源是否有应用更新，不会安装任何内容。|Comprueba actualizaciones de las fuentes configuradas de Flatpak. No se instalará nada.|Vérifiez les mises à jour des dépôts Flatpak configurés. Rien ne sera installé.|Controlla gli aggiornamenti dei repository Flatpak configurati. Non verrà installato nulla.
No unambiguous default browser was selected.|स्पष्ट पूर्वनिर्धारित ब्राउजर छानिएन।|स्पष्ट डिफ़ॉल्ट ब्राउज़र नहीं चुना गया।|未选择明确的默认浏览器。|No se seleccionó un navegador predeterminado inequívoco.|Aucun navigateur par défaut n’a été sélectionné sans ambiguïté.|Non è stato selezionato un browser predefinito univoco.
"""


_ROWS += """
Nepali speech recognizer|नेपाली बोली चिन्ने इन्जिन|नेपाली पहचान इंजन|尼泊尔语识别引擎|Reconocedor nepalí|Reconnaissance du népalais|Riconoscitore nepalese
Local models:|स्थानीय मोडेलहरू:|स्थानीय मॉडल:|本地模型：|Modelos locales:|Modèles locaux :|Modelli locali:
Configure model selections below.|तल मोडेलका विकल्प छान्नुहोस्।|नीचे मॉडल चुनें।|在下方配置模型选择。|Configura los modelos abajo.|Configurez les modèles ci-dessous.|Configura i modelli qui sotto.
Alternative transcription: {text}|अर्को पहिचान: {text}|वैकल्पिक लिपि: {text}|备用转录：{text}|Transcripción alternativa: {text}|Transcription alternative : {text}|Trascrizione alternativa: {text}
[a: alternative] |[a: अर्को विकल्प] |[a: विकल्प] |[a: 备用] |[a: alternativa] |[a: alternative] |[a: alternativa] 
Ready|तयार|तैयार|就绪|Listo|Prêt|Pronto
Transcribing|बोली लेख्दै|लिप्यंतरण|正在转录|Transcribiendo|Transcription|Trascrizione
Review goal|अनुरोध जाँच्नुहोस्|अनुरोध देखें|审核请求|Revisar petición|Vérifier la demande|Controlla richiesta
Voice error|आवाजको त्रुटि|आवाज़ त्रुटि|语音错误|Error de voz|Erreur vocale|Errore vocale
Visible desktop control is disabled in settings.|सेटिङमा डेस्कटप नियन्त्रण बन्द छ।|सेटिंग्स में डेस्कटॉप नियंत्रण बंद है।|设置中已禁用桌面控制。|El control del escritorio está desactivado.|Le contrôle du bureau est désactivé.|Il controllo del desktop è disattivato.
No application updates were found in the authorized Flatpak check.|अनुमति दिइएको Flatpak जाँचमा एप अपडेट भेटिएन।|स्वीकृत Flatpak जाँच में अपडेट नहीं मिला।|授权的 Flatpak 检查未发现应用更新。|La comprobación de Flatpak no encontró actualizaciones.|La vérification Flatpak autorisée n’a trouvé aucune mise à jour.|Il controllo Flatpak autorizzato non ha trovato aggiornamenti.
Update declined.|अपडेट अस्वीकार भयो।|अपडेट अस्वीकार हुआ।|更新已拒绝。|Actualización rechazada.|Mise à jour refusée.|Aggiornamento rifiutato.
Please run the approved update in your terminal: {command}|अनुमति दिइएको अपडेट टर्मिनलमा चलाउनुहोस्: {command}|स्वीकृत अपडेट टर्मिनल में चलाएँ: {command}|请在终端运行已批准的更新：{command}|Ejecuta la actualización aprobada en tu terminal: {command}|Exécutez la mise à jour autorisée dans votre terminal : {command}|Esegui l’aggiornamento approvato nel terminale: {command}
{app} has a system installation update. It may require administrator authentication.|{app} को सिस्टम स्थापनाको अपडेट छ। प्रशासकको प्रमाणीकरण आवश्यक पर्न सक्छ।|{app} के सिस्टम इंस्टॉल का अपडेट है। व्यवस्थापक प्रमाणीकरण आवश्यक हो सकता है।|{app} 有系统级安装更新，可能需要管理员身份验证。|{app} tiene una actualización del sistema. Puede requerir autenticación de administrador.|{app} a une mise à jour système qui peut nécessiter une authentification administrateur.|{app} ha un aggiornamento di sistema. Potrebbe richiedere autenticazione amministratore.
Update the per-user installation of {app} using its configured remote.|{app} को प्रयोगकर्तास्तरको स्थापना त्यसको स्रोतबाट अपडेट गर्नुहोस्।|{app} के उपयोगकर्ता इंस्टॉल को कॉन्फ़िगर स्रोत से अपडेट करें।|通过配置的源更新 {app} 的用户级安装。|Actualiza la instalación de usuario de {app} desde su fuente configurada.|Mettez à jour l’installation utilisateur de {app} depuis son dépôt configuré.|Aggiorna l’installazione utente di {app} dal repository configurato.
Desktop and voice interaction resumed.|डेस्कटप र आवाजको काम फेरि सुरु भयो।|डेस्कटॉप और आवाज़ फिर शुरू हुई।|桌面和语音交互已恢复。|Se reanudó la interacción de escritorio y voz.|Interaction bureau et voix reprise.|Interazione desktop e voce ripresa.
Forge is paused while you control authentication. Close the trusted prompt, then type 'authorization complete' or 'cancel authorization'.|प्रमाणीकरण तपाईंको नियन्त्रणमा हुँदा फोर्ज रोकिएको छ। विश्वासिलो विन्डो बन्द गरेर 'authorization complete' वा 'cancel authorization' लेख्नुहोस्।|प्रमाणीकरण आपके नियंत्रण में है और Forge रुका है। विश्वसनीय विंडो बंद करके 'authorization complete' या 'cancel authorization' लिखें।|身份验证由您控制，Forge 已暂停。关闭可信提示后输入 'authorization complete' 或 'cancel authorization'。|Forge está en pausa mientras controlas la autenticación. Cierra la ventana de confianza y escribe 'authorization complete' o 'cancel authorization'.|Forge est en pause pendant votre authentification. Fermez la fenêtre de confiance puis tapez 'authorization complete' ou 'cancel authorization'.|Forge è in pausa durante l’autenticazione. Chiudi la finestra fidata e digita 'authorization complete' o 'cancel authorization'.
More than one installed application matches that name. Choose the full application name: {choices}.|त्यो नामसँग एकभन्दा बढी स्थापित एप मिल्छन्। पूरा एप नाम छान्नुहोस्: {choices}।|उस नाम से कई इंस्टॉल ऐप मिलते हैं। पूरा नाम चुनें: {choices}।|多个已安装应用与该名称匹配。请选择完整应用名：{choices}。|Hay varias aplicaciones instaladas con ese nombre. Elige el nombre completo: {choices}.|Plusieurs applications installées correspondent. Choisissez le nom complet : {choices}.|Più applicazioni installate corrispondono. Scegli il nome completo: {choices}.
No research session has been completed yet.|अहिलेसम्म अनुसन्धान सत्र पूरा भएको छैन।|अभी कोई शोध सत्र पूरा नहीं हुआ।|尚未完成研究会话。|Aún no se ha completado una investigación.|Aucune recherche n’a encore été terminée.|Nessuna ricerca è stata ancora completata.
What topic should I research?|कुन विषयको अनुसन्धान गरौँ?|किस विषय पर शोध करूँ?|要研究什么主题？|¿Qué tema investigo?|Quel sujet dois-je rechercher ?|Quale argomento devo ricercare?
Tell me what topic you want me to research.|कुन विषय अनुसन्धान गर्नुपर्छ भन्नुहोस्।|बताएँ किस विषय पर शोध करना है।|请告诉我要研究的主题。|Dime qué tema quieres investigar.|Dites-moi quel sujet rechercher.|Dimmi quale argomento ricercare.
Verified source evidence|प्रमाणित स्रोतका तथ्य|सत्यापित स्रोत प्रमाण|已核实的来源证据|Evidencia verificada|Preuves vérifiées|Evidenze verificate
I found these source passages, but could not corroborate a complete answer across independent sources.|यी स्रोतका अंश भेटिए, तर स्वतन्त्र स्रोतहरूबाट पूरा जवाफ प्रमाणित गर्न सकिनँ।|ये स्रोत अंश मिले, लेकिन स्वतंत्र स्रोतों से पूरा उत्तर प्रमाणित नहीं कर सका।|找到了以下来源片段，但无法通过独立来源核实完整答案。|Encontré estos pasajes, pero no pude corroborar una respuesta completa con fuentes independientes.|J’ai trouvé ces passages, sans pouvoir corroborer une réponse complète entre sources indépendantes.|Ho trovato questi passaggi, ma non ho potuto corroborare una risposta completa tra fonti indipendenti.
Forge is ready. The microphone only records after you press Enter.|फोर्ज तयार छ। Enter थिचेपछि मात्र माइक्रोफोनले रेकर्ड गर्छ।|Forge तैयार है। Enter दबाने के बाद ही माइक्रोफ़ोन रिकॉर्ड करता है।|Forge 已就绪，只有按 Enter 后麦克风才录音。|Forge está listo. El micrófono solo graba al pulsar Enter.|Forge est prêt. Le microphone enregistre seulement après Entrée.|Forge è pronto. Il microfono registra solo dopo Invio.
Press Enter to speak a goal, or type q to quit: |अनुरोध बोल्न Enter थिच्नुहोस् वा बन्द गर्न q लेख्नुहोस्: |अनुरोध बोलने के लिए Enter या बाहर निकलने के लिए q लिखें: |按 Enter 说出请求，或输入 q 退出：|Pulsa Enter para hablar o escribe q para salir: |Appuyez sur Entrée pour parler ou q pour quitter : |Premi Invio per parlare o q per uscire: 
Forge is ready. Type a request, 'voice' to speak, or 'q' to quit.|फोर्ज तयार छ। अनुरोध लेख्नुहोस्, बोल्न 'voice' वा बन्द गर्न 'q' लेख्नुहोस्।|Forge तैयार है। अनुरोध लिखें, बोलने के लिए 'voice' या बाहर निकलने के लिए 'q' लिखें।|Forge 已就绪。输入请求、'voice' 说话或 'q' 退出。|Forge está listo. Escribe una petición, 'voice' para hablar o 'q' para salir.|Forge est prêt. Saisissez une demande, 'voice' pour parler ou 'q' pour quitter.|Forge è pronto. Digita una richiesta, 'voice' per parlare o 'q' per uscire.
You: |तपाईं: |आप: |您：|Tú: |Vous : |Tu: 
Offline voice ready|अफलाइन आवाज तयार छ|ऑफ़लाइन आवाज़ तैयार है|离线语音已就绪|Voz sin conexión lista|Voix hors ligne prête|Voce offline pronta
Voice assets not prepared|आवाजका मोडेल तयार छैनन्|आवाज़ के मॉडल तैयार नहीं हैं|语音模型尚未准备|Modelos de voz sin preparar|Modèles vocaux non préparés|Modelli vocali non preparati
Offline voice assets ready.|अफलाइन आवाजका मोडेल तयार छन्।|ऑफ़लाइन आवाज़ के मॉडल तैयार हैं।|离线语音模型已就绪。|Modelos de voz sin conexión listos.|Modèles vocaux hors ligne prêts.|Modelli vocali offline pronti.
Press Enter without typing to start recording.|रेकर्ड गर्न केही नलेखी Enter थिच्नुहोस्।|रिकॉर्डिंग शुरू करने के लिए बिना कुछ लिखे Enter दबाएँ।|直接按 Enter 开始录音。|Pulsa Enter sin escribir para grabar.|Appuyez sur Entrée sans rien saisir pour enregistrer.|Premi Invio senza digitare per registrare.
Microphone input is overloaded. Lower the microphone gain and speak again.|माइक्रोफोनको आवाज अत्यधिक छ। इनपुटको स्तर घटाएर फेरि बोल्नुहोस्।|माइक्रोफ़ोन का इनपुट बहुत तेज़ है। गेन कम करके दोबारा बोलें।|麦克风输入过载。降低增益后重试。|La entrada del micrófono está saturada. Baja la ganancia y habla de nuevo.|Le microphone sature. Réduisez le gain puis reparlez.|L'ingresso del microfono è saturo. Riduci il guadagno e parla ancora.
Close Forge-opened work applications when finished|काम सकिएपछि फोर्जले खोलेका एप बन्द गर्नुहोस्|काम पूरा होने पर Forge द्वारा खोले ऐप बंद करें|工作完成后关闭 Forge 打开的应用|Cerrar las aplicaciones abiertas por Forge al terminar|Fermer les applications ouvertes par Forge à la fin|Chiudi le app aperte da Forge alla fine del lavoro
No Forge-opened work windows need closing.|फोर्जले खोलेका बन्द गर्नुपर्ने विन्डो छैनन्।|Forge द्वारा खोली कोई विंडो बंद करने की ज़रूरत नहीं है।|没有需要关闭的 Forge 工作窗口。|No hay ventanas de trabajo de Forge que cerrar.|Aucune fenêtre de travail Forge à fermer.|Nessuna finestra di lavoro di Forge da chiudere.
Closed {closed} Forge-opened work windows.|फोर्जले खोलेका {closed} कामका विन्डो बन्द भए।|Forge द्वारा खोली {closed} कार्य विंडो बंद हुईं।|已关闭 {closed} 个 Forge 工作窗口。|Se cerraron {closed} ventanas de trabajo de Forge.|{closed} fenêtres de travail Forge fermées.|Chiuse {closed} finestre di lavoro di Forge.
Closed {closed} work windows. {pending} may need your attention to save changes.|{closed} विन्डो बन्द भए। {pending} विन्डोमा परिवर्तन सुरक्षित गर्न तपाईंको सहयोग चाहिन सक्छ।|{closed} विंडो बंद हुईं। {pending} में बदलाव सहेजने की ज़रूरत हो सकती है।|已关闭 {closed} 个窗口。{pending} 个可能需要您保存更改。|Se cerraron {closed} ventanas. {pending} pueden requerir que guardes cambios.|{closed} fenêtres fermées. {pending} peuvent demander un enregistrement.|Chiuse {closed} finestre. {pending} potrebbero richiedere il salvataggio.
Choose one exact installed application to close.|बन्द गर्न एउटा स्थापित एपको सही नाम छान्नुहोस्।|बंद करने के लिए एक इंस्टॉल ऐप का सही नाम चुनें।|请选择一个确切的已安装应用进行关闭。|Elige una aplicación instalada concreta para cerrar.|Choisissez une application installée précise à fermer.|Scegli una singola app installata da chiudere.
Requested normal closure of {app}. Follow any save prompt.|{app} बन्द गर्न अनुरोध गरियो। सुरक्षित गर्ने सूचना आए त्यसलाई पालना गर्नुहोस्।|{app} को बंद करने का अनुरोध किया। सहेजने का संकेत आए तो उसका पालन करें।|已请求正常关闭 {app}。请处理保存提示。|Se solicitó cerrar {app}. Atiende los avisos de guardado.|Fermeture normale de {app} demandée. Suivez les invites d’enregistrement.|Chiusura normale di {app} richiesta. Segui eventuali richieste di salvataggio.
Bring {app} to the foreground to close it safely.|सुरक्षित रूपमा बन्द गर्न {app} अगाडि ल्याउनुहोस्।|सुरक्षित रूप से बंद करने के लिए {app} को सामने लाएँ।|请将 {app} 切换到前台以安全关闭。|Trae {app} al primer plano para cerrarla con seguridad.|Placez {app} au premier plan pour la fermer en toute sécurité.|Porta {app} in primo piano per chiuderla in sicurezza.
"""

CATALOGUES: dict[str, dict[str, str]] = {code: {} for code in LANGUAGES}
for row in _ROWS.strip().splitlines():
    if not row.strip():
        continue
    source, *translations = row.split("|")
    if len(translations) != len(_CODES):
        raise ValueError(f"Incomplete translation row: {source}")
    for code, translated in zip(_CODES, translations, strict=True):
        CATALOGUES[code][source] = translated


def tr(language: str, message: str, **values: object) -> str:
    template = CATALOGUES.get(language, {}).get(message, message)
    return template.format(**values) if values else template
