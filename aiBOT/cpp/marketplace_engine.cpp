#include <algorithm>
#include <cctype>
#include <iostream>
#include <sstream>
#include <string>

namespace {

std::string lower_ascii(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return value;
}

bool contains_any(const std::string& text, const std::string* words, size_t count) {
    for (size_t i = 0; i < count; ++i) {
        if (text.find(words[i]) != std::string::npos) {
            return true;
        }
    }
    return false;
}

std::string json_escape(const std::string& value) {
    std::ostringstream result;
    for (unsigned char c : value) {
        switch (c) {
            case '"': result << "\\\""; break;
            case '\\': result << "\\\\"; break;
            case '\b': result << "\\b"; break;
            case '\f': result << "\\f"; break;
            case '\n': result << "\\n"; break;
            case '\r': result << "\\r"; break;
            case '\t': result << "\\t"; break;
            default:
                if (c < 0x20) {
                    result << "\\u" << std::hex << static_cast<int>(c) << std::dec;
                } else {
                    result << c;
                }
        }
    }
    return result.str();
}

}  // namespace

int main() {
    std::ostringstream input_stream;
    input_stream << std::cin.rdbuf();
    std::string text = lower_ascii(input_stream.str());

    const std::string code_words[] = {
        "code", "python", "c++", "cpp", "javascript", "typescript", "html",
        "css", "api", "bug", "error", "function", "class", "код", "программ",
        "функц", "ошибк", "пайтон", "с++", "бэк", "фронт"
    };
    const std::string marketplace_words[] = {
        "marketplace", "товар", "заказ", "доставка", "магазин",
        "seller", "buyer", "продав", "покуп", "площадк", "цена"
    };
    const std::string product_words[] = {
        "design", "interface", "ui", "ux", "дизайн", "интерфейс", "макет",
        "landing", "страниц", "mobile", "мобиль"
    };

    std::string category = "general";
    std::string intent = "answer";
    std::string guidance = "Дай практичный и структурированный ответ.";
    int confidence = 55;

    if (contains_any(text, code_words, sizeof(code_words) / sizeof(code_words[0]))) {
        category = "development";
        intent = "build";
        guidance = "Предложи рабочий код, объясни ключевые решения и укажи как проверить.";
        confidence = 90;
    } else if (contains_any(text, marketplace_words, sizeof(marketplace_words) / sizeof(marketplace_words[0]))) {
        category = "marketplace";
        intent = "commerce";
        guidance = "Учитывай товары, продавцов, покупателей, цены и логику заказа.";
        confidence = 88;
    } else if (contains_any(text, product_words, sizeof(product_words) / sizeof(product_words[0]))) {
        category = "product_design";
        intent = "design";
        guidance = "Предложи понятную структуру, UX-сценарий и визуальную систему.";
        confidence = 84;
    }

    std::cout << "{\"category\":\"" << json_escape(category)
              << "\",\"intent\":\"" << json_escape(intent)
              << "\",\"confidence\":" << confidence
              << ",\"guidance\":\"" << json_escape(guidance)
              << "\"}\n";
    return 0;
}

